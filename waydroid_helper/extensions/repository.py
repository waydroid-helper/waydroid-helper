"""Catalog fetching/caching and local installed extension database."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import aiofiles
import httpx
import yaml

from waydroid_helper.extensions.models import Catalog, HooksSpec, InstalledPackage, Release
from waydroid_helper.util.host import host_data_dir
from waydroid_helper.util.log import logger

DEFAULT_REMOTE_BASE = "https://raw.githubusercontent.com/waydroid-helper/extension-catalog/main/"
HOOKS_FILENAME = "hooks.yaml"
NO_CACHE_HEADERS = {"Cache-Control": "no-cache", "Pragma": "no-cache"}


class ExtensionRepository:
    """Manages the v2 catalog index cache and local installed extension records."""

    def __init__(
        self,
        storage_dir: str | Path | None = None,
        remote_base: str | None = None,
    ) -> None:
        self.storage_dir = Path(storage_dir or host_data_dir() / os.getenv("PROJECT_NAME", "waydroid-helper"))
        raw_remote = (
            remote_base
            or os.environ.get("WAYDROID_EXTENSIONS_REMOTE")
            or DEFAULT_REMOTE_BASE
        )
        self.remote_base = raw_remote if raw_remote.endswith("/") else f"{raw_remote}/"
        self.index_cache_path = self.storage_dir / "extension-catalog.json"
        self.local_v2_dir = self.storage_dir / "local_v2"
        self.legacy_local_dir = self.storage_dir / "local"

    def resolve_remote_url(self, rel_path: str) -> str:
        return f"{self.remote_base}{rel_path.lstrip('/')}"

    async def load_or_fetch_index(self) -> Catalog:
        # Browsing can use the last readable snapshot, even if it lists no releases.
        # Refresh and install preparation call fetch_remote_index directly: a release
        # can change its hooks without changing its version.
        cached = await self.load_cached_index()
        if cached is not None:
            return cached
        return await self.fetch_remote_index()

    async def fetch_remote_index(self, timeout: float = 30.0) -> Catalog:
        url = self.resolve_remote_url("index.json")
        parsed = urlparse(url)
        if parsed.scheme == "file":
            local_file = Path(unquote(parsed.path))
            async with aiofiles.open(local_file, "r", encoding="utf-8") as fh:
                data = json.loads(await fh.read())
        else:
            async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
                response = await client.get(url, headers=NO_CACHE_HEADERS)
                response.raise_for_status()
                data = response.json()

        catalog = Catalog.from_dict(data)
        if parsed.scheme != "file":
            try:
                await self.save_cached_index(data)
            except Exception as exc:
                logger.warning(f"Failed to cache v2 index {self.index_cache_path}: {exc}")
        return catalog

    async def save_cached_index(self, raw_data: dict[str, Any]) -> None:
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        # Different helper instances can refresh concurrently. Give each writer
        # its own staging file on the same filesystem, then publish it atomically.
        with tempfile.TemporaryDirectory(dir=self.storage_dir, prefix=".catalog-") as tmp:
            tmp_path = Path(tmp) / self.index_cache_path.name
            async with aiofiles.open(tmp_path, "w", encoding="utf-8") as fh:
                await fh.write(json.dumps(raw_data, ensure_ascii=False, indent=2))
            tmp_path.replace(self.index_cache_path)

    async def load_cached_index(self) -> Catalog | None:
        if urlparse(self.remote_base).scheme == "file":
            return None
        try:
            async with aiofiles.open(self.index_cache_path, "r", encoding="utf-8") as fh:
                data = json.loads(await fh.read())
            return Catalog.from_dict(data)
        except FileNotFoundError:
            return None
        except Exception as exc:
            logger.warning(f"Failed to read cached v2 index {self.index_cache_path}: {exc}")
            return None

    async def fetch_release_hooks(self, release: Release, timeout: float = 30.0) -> HooksSpec:
        url = self.resolve_remote_url(f"{release.path}/{HOOKS_FILENAME}")
        parsed = urlparse(url)
        if parsed.scheme == "file":
            try:
                async with aiofiles.open(unquote(parsed.path), "r", encoding="utf-8") as fh:
                    contents = await fh.read()
            except FileNotFoundError:
                if HOOKS_FILENAME in release.files:
                    raise
                return HooksSpec()
        else:
            async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
                response = await client.get(url, headers=NO_CACHE_HEADERS)
                if response.status_code == 404 and HOOKS_FILENAME not in release.files:
                    return HooksSpec()
                response.raise_for_status()
                contents = response.text

        hooks = yaml.safe_load(contents)
        if hooks is not None and not isinstance(hooks, dict):
            raise ValueError(f"{url} must contain a mapping of hooks")
        return HooksSpec.from_dict(hooks)

    async def is_installed(self, extension_id: str) -> bool:
        catalog = await self.load_cached_index() or Catalog.empty()
        return extension_id in await self.load_installed(catalog)

    def load_local_records(self) -> dict[str, InstalledPackage]:
        """Read v2 receipts without a catalog, including before the GUI loop starts."""
        installed: dict[str, InstalledPackage] = {}
        if self.local_v2_dir.is_dir():
            for entry in sorted(self.local_v2_dir.iterdir()):
                record_path = entry / "record.json"
                if not entry.is_dir() or not record_path.is_file():
                    continue
                try:
                    data = json.loads(record_path.read_text(encoding="utf-8"))
                    pkg = InstalledPackage.from_dict(data)
                    installed[pkg.extension_id] = pkg
                except Exception as exc:
                    logger.warning(f"Skipping corrupted v2 installed record {record_path}: {exc}")

        return installed

    async def load_installed(self, catalog: Catalog) -> dict[str, InstalledPackage]:
        installed = await asyncio.to_thread(self.load_local_records)
        # Load legacy v1 records if not already migrated to v2.
        if self.legacy_local_dir.is_dir():
            for entry in sorted(self.legacy_local_dir.iterdir()):
                desc_path = entry / "desc"
                if not entry.is_dir() or not desc_path.is_file():
                    continue
                try:
                    async with aiofiles.open(desc_path, "r", encoding="utf-8") as fh:
                        desc_data = json.loads(await fh.read())
                    legacy_hooks: dict[str, Any] | None = None
                    install_file = entry / "install"
                    if install_file.is_file():
                        async with aiofiles.open(install_file, "r", encoding="utf-8") as fh:
                            legacy_hooks = yaml.safe_load(await fh.read()) or {}
                    pkg = InstalledPackage.from_legacy_desc(
                        desc=desc_data,
                        legacy_dir_name=entry.name,
                        catalog=catalog,
                        legacy_hooks_raw=legacy_hooks,
                    )
                    if pkg.extension_id not in installed:
                        installed[pkg.extension_id] = pkg
                except Exception as exc:
                    logger.warning(f"Skipping unreadable legacy record {desc_path}: {exc}")

        return installed

    @contextmanager
    def installed_transaction(
        self, new: InstalledPackage | None, removed: list[InstalledPackage]
    ) -> Iterator[Callable[[], None]]:
        """Keep the previous records until both the CLI and the local write succeed."""
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.storage_dir, prefix=".ext-records-") as tmp:
            staging = Path(tmp)
            old_dirs: dict[Path, Path] = {}
            records = [*removed, new] if new else removed
            for record in records:
                paths = [self.local_v2_dir / record.extension_id]
                if record.legacy_dir_name:
                    paths.append(self.legacy_local_dir / record.legacy_dir_name)
                for path in paths:
                    if path.is_dir() and path not in old_dirs:
                        old_dirs[path] = staging / str(len(old_dirs))

            pending = staging / "new"
            if new:
                pending.mkdir()
                (pending / "record.json").write_text(
                    json.dumps(new.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
                )
                self.local_v2_dir.mkdir(exist_ok=True)

            published: Path | None = None

            def commit() -> None:
                nonlocal published
                for old, backup in old_dirs.items():
                    old.rename(backup)
                if new:
                    dest = self.local_v2_dir / new.extension_id
                    pending.rename(dest)
                    published = dest

            try:
                yield commit
            except BaseException:
                if published is not None:
                    published.rename(pending)
                for old, backup in reversed(old_dirs.items()):
                    if backup.exists():
                        backup.rename(old)
                raise

    async def save_installed(self, record: InstalledPackage) -> None:
        with self.installed_transaction(record, []) as commit:
            commit()

    async def delete_installed(self, record: InstalledPackage) -> None:
        with self.installed_transaction(None, [record]) as commit:
            commit()
