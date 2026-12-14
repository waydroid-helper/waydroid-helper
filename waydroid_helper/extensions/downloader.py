"""Streaming async downloader with checksum-verified source caching and fresh recipe staging."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

import aiofiles
import httpx

from waydroid_helper.extensions.models import Release, SourceSpec
from waydroid_helper.extensions.repository import (
    HOOKS_FILENAME,
    NO_CACHE_HEADERS,
    ExtensionRepository,
)
from waydroid_helper.util.log import logger

ProgressCallback = Callable[[str, int, int], None]
CHUNK_SIZE = 64 * 1024
_FICLONE = 0x40049409
_HEX_RE = re.compile(r"^[0-9a-f]+$")


@dataclass(frozen=True)
class _Checksum:
    algorithm: str
    digest: str

    @classmethod
    def select(cls, sha256: str | None, md5: str | None) -> "_Checksum | None":
        # Cache naming, local verification and streaming must agree when a
        # recipe supplies both hashes. Always prefer the stronger digest.
        for algorithm, value in (("sha256", sha256), ("md5", md5)):
            if value:
                return cls(algorithm, value.strip().lower())
        return None

    def matches_file(self, path: Path) -> bool:
        hasher = hashlib.new(self.algorithm)
        with path.open("rb") as stream:
            while chunk := stream.read(CHUNK_SIZE):
                hasher.update(chunk)
        return hasher.hexdigest() == self.digest


async def verify_checksum(
    file_path: Path,
    sha256: str | None = None,
    md5: str | None = None,
) -> bool:
    if not file_path.is_file():
        return False
    checksum = _Checksum.select(sha256, md5)
    return checksum is None or await asyncio.to_thread(checksum.matches_file, file_path)


def _safe_join(root: Path, rel_path: str) -> Path:
    base = root.resolve()
    candidate = (base / rel_path).resolve()
    if candidate == base or not candidate.is_relative_to(base):
        raise ValueError(f"Unsafe relative path: {rel_path}")
    return candidate


def _stage_cached_file(src: Path, dest: Path) -> None:
    """Place a verified cached source into startdir without duplicating storage when possible."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Prefer a copy-on-write reflink so recipes cannot mutate the shared cache inode.
    try:
        with src.open("rb") as src_fh, dest.open("wb") as dst_fh:
            fcntl.ioctl(dst_fh.fileno(), _FICLONE, src_fh.fileno())
        return
    except OSError:
        dest.unlink(missing_ok=True)

    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest)


class ExtensionDownloader:
    """Stages fresh release recipes in startdir and caches only checksum-verified sources."""

    def __init__(self, cache_dir: str | Path, repository: ExtensionRepository) -> None:
        self.cache_root = Path(cache_dir) / "extensions_v2"
        self.sources_dir = self.cache_root / "sources"
        self.repository = repository

    def source_cache_path(self, source: SourceSpec) -> Path | None:
        """Return a content-addressed cache path for sources with a declared checksum."""
        checksum = _Checksum.select(source.sha256, source.md5)
        if checksum is None:
            return None
        if not _HEX_RE.fullmatch(checksum.digest):
            raise ValueError(f"Invalid {checksum.algorithm} checksum for {source.filename}: {checksum.digest}")
        return self.sources_dir / f"{checksum.algorithm}-{checksum.digest}"

    async def download_url(
        self,
        client: httpx.AsyncClient,
        url: str,
        dest_path: Path,
        sha256: str | None = None,
        md5: str | None = None,
        retries: int = 3,
        delay: float = 2.0,
        display_name: str | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> Path:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        label = display_name or dest_path.name
        parsed = urlparse(url)

        if parsed.scheme == "file":
            src_file = Path(unquote(parsed.path))
            if not src_file.is_file():
                raise FileNotFoundError(f"Local source not found: {src_file}")
            await asyncio.to_thread(shutil.copy2, src_file, dest_path)
            if not await verify_checksum(dest_path, sha256=sha256, md5=md5):
                dest_path.unlink(missing_ok=True)
                raise ValueError(f"Checksum mismatch for {label}")
            size = dest_path.stat().st_size
            if on_progress:
                on_progress(label, size, size)
            return dest_path

        checksum = _Checksum.select(sha256, md5)
        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            part_path = dest_path.with_name(f"{dest_path.name}.part")
            try:
                hasher = hashlib.new(checksum.algorithm) if checksum else None
                downloaded = 0

                async with client.stream("GET", url, headers=NO_CACHE_HEADERS) as response:
                    response.raise_for_status()
                    total = int(response.headers.get("Content-Length") or 0)
                    async with aiofiles.open(part_path, "wb") as fh:
                        async for chunk in response.aiter_bytes(CHUNK_SIZE):
                            await fh.write(chunk)
                            downloaded += len(chunk)
                            if hasher:
                                hasher.update(chunk)
                            if on_progress:
                                on_progress(label, downloaded, total)

                if downloaded == 0:
                    raise ValueError(f"Downloaded file is empty: {url}")

                if checksum and hasher and hasher.hexdigest() != checksum.digest:
                    raise ValueError(
                        f"{checksum.algorithm} mismatch for {label}: "
                        f"expected {checksum.digest}, got {hasher.hexdigest()}"
                    )

                os.replace(part_path, dest_path)
                logger.info(f"Downloaded and verified {label} -> {dest_path}")
                return dest_path
            except Exception as exc:
                last_err = exc
                part_path.unlink(missing_ok=True)
                if attempt < retries:
                    logger.warning(
                        f"Download attempt {attempt}/{retries} failed for {url}: {exc}. "
                        f"Retrying in {delay}s..."
                    )
                    await asyncio.sleep(delay)

        raise RuntimeError(f"Failed to download {url} after {retries} attempts: {last_err}")

    async def download_release(
        self,
        extension_id: str,
        release: Release,
        host_arch: str,
        startdir: Path,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        sources: list[SourceSpec] = release.sources_for_arch(host_arch)
        if (release.sources or not release.files) and not sources:
            raise ValueError(
                f"Release {extension_id}@{release.id} has no download sources for arch '{host_arch}'"
            )

        async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
            # Always fetch repository scripts/assets fresh into startdir (like AUR PKGBUILD).
            # The installation plan already carries freshly fetched release hooks.
            for fname in release.files:
                if fname == HOOKS_FILENAME:
                    continue
                url = self.repository.resolve_remote_url(f"{release.path}/{fname}")
                await self.download_url(
                    client,
                    url,
                    _safe_join(startdir, fname),
                    display_name=fname,
                )

            # Reuse the local source cache only when a checksum verifies the archive.
            for src in sources:
                dest = _safe_join(startdir, src.filename)
                cached = self.source_cache_path(src)
                if cached is None:
                    await self.download_url(
                        client,
                        src.url,
                        dest,
                        display_name=src.filename,
                        on_progress=on_progress,
                    )
                    continue

                if await verify_checksum(cached, sha256=src.sha256, md5=src.md5):
                    logger.info(f"Using verified cached source {cached} for {src.filename}")
                    if on_progress:
                        size = cached.stat().st_size
                        on_progress(src.filename, size, size)
                else:
                    await self.download_url(
                        client,
                        src.url,
                        cached,
                        sha256=src.sha256,
                        md5=src.md5,
                        display_name=src.filename,
                        on_progress=on_progress,
                    )
                await asyncio.to_thread(_stage_cached_file, cached, dest)
