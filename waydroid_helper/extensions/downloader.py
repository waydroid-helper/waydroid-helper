"""Streaming async downloader with checksum-verified source caching and fresh recipe staging."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import os
import re
import shutil
from collections.abc import Callable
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


def compute_file_hash(file_path: Path, algorithm: str) -> str:
    hasher = hashlib.new(algorithm)
    with file_path.open("rb") as fh:
        while chunk := fh.read(CHUNK_SIZE):
            hasher.update(chunk)
    return hasher.hexdigest()


async def verify_checksum(
    file_path: Path,
    sha256: str | None = None,
    md5: str | None = None,
) -> bool:
    if not file_path.is_file():
        return False
    loop = asyncio.get_running_loop()
    if sha256:
        actual = await loop.run_in_executor(None, compute_file_hash, file_path, "sha256")
        return actual.lower() == sha256.strip().lower()
    if md5:
        actual = await loop.run_in_executor(None, compute_file_hash, file_path, "md5")
        return actual.lower() == md5.strip().lower()
    return True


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
        if source.sha256:
            digest = source.sha256.strip().lower()
            if not _HEX_RE.fullmatch(digest):
                raise ValueError(f"Invalid SHA-256 checksum for {source.filename}: {source.sha256}")
            return self.sources_dir / f"sha256-{digest}"
        if source.md5:
            digest = source.md5.strip().lower()
            if not _HEX_RE.fullmatch(digest):
                raise ValueError(f"Invalid MD5 checksum for {source.filename}: {source.md5}")
            return self.sources_dir / f"md5-{digest}"
        return None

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
            shutil.copy2(src_file, dest_path)
            if not await verify_checksum(dest_path, sha256=sha256, md5=md5):
                dest_path.unlink(missing_ok=True)
                raise ValueError(f"Checksum mismatch for {label}")
            size = dest_path.stat().st_size
            if on_progress:
                on_progress(label, size, size)
            return dest_path

        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            part_path = dest_path.with_name(f"{dest_path.name}.part")
            try:
                sha_hasher = hashlib.sha256() if sha256 else None
                md5_hasher = hashlib.md5() if (not sha256 and md5) else None
                downloaded = 0

                async with client.stream("GET", url, headers=NO_CACHE_HEADERS) as response:
                    response.raise_for_status()
                    total = int(response.headers.get("Content-Length") or 0)
                    async with aiofiles.open(part_path, "wb") as fh:
                        async for chunk in response.aiter_bytes(CHUNK_SIZE):
                            await fh.write(chunk)
                            downloaded += len(chunk)
                            if sha_hasher:
                                sha_hasher.update(chunk)
                            if md5_hasher:
                                md5_hasher.update(chunk)
                            if on_progress:
                                on_progress(label, downloaded, total)

                if downloaded == 0:
                    raise ValueError(f"Downloaded file is empty: {url}")

                if sha_hasher and sha256 and sha_hasher.hexdigest().lower() != sha256.strip().lower():
                    raise ValueError(
                        f"SHA-256 mismatch for {label}: "
                        f"expected {sha256}, got {sha_hasher.hexdigest()}"
                    )
                if md5_hasher and md5 and md5_hasher.hexdigest().lower() != md5.strip().lower():
                    raise ValueError(
                        f"MD5 mismatch for {label}: "
                        f"expected {md5}, got {md5_hasher.hexdigest()}"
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
