"""Asynchronous transport and per-application XtMapper profile snapshots."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from gettext import gettext as _
import json
from types import MappingProxyType
from typing import Mapping

from waydroid_helper.util.adb_helper import open_device_process
from waydroid_helper.util.log import logger

from .codec import ProfileCodec
from .controls import Size
from .profile import Profile

# init creates the socket before the VM is ready to accept connections.
# Keep the JSON on stdin, outside the shell command and its argument limit.
PROFILE_COMMAND = """
importer=/system/framework/wdh-xtprofiles.dex
test -f "$importer" || exit 42
# init serves a single request at a time. Serialize even across separate
# Helper processes, without creating lock files or passing data via argv.
{
    if command -v flock >/dev/null; then
        flock -x 9 || exit 1
    fi
    for i in $(seq 1 40); do
        [ "$(getprop init.svc.wdh_xtprofiles)" != running ] && break
        sleep 0.05
    done
    setprop debug.wdh.xtmapper profiles || exit 1
    for i in $(seq 1 80); do
        if [ -S /dev/socket/wdh_xtprofiles ]; then
            nc -W 10 -U /dev/socket/wdh_xtprofiles 2>/dev/null && exit 0
        fi
        sleep 0.05
    done
    exit 1
} 9<"$importer"
"""


class MissingImporter(RuntimeError):
    def __init__(self):
        super().__init__(_("Update the XtMapper extension and restart Waydroid to edit controls."))


class ProfileChanged(RuntimeError):
    def __init__(self):
        super().__init__(
            _("The XtMapper profile changed. Cancel and reopen the editor before saving.")
        )


@dataclass(frozen=True, slots=True)
class Snapshot:
    package: str
    user: int
    revision: str
    source: str
    target: str
    bound: str
    labels: Mapping[int, str]
    profile: Profile

    @property
    def copying(self) -> bool:
        return bool(self.source and self.source != self.target)

    @classmethod
    def decode(cls, package: str, response: dict, size: Size) -> Snapshot:
        if response.get("protocol") != 2:
            raise MissingImporter()
        if response.get("package") != package or type(response.get("user")) is not int:
            raise ProfileChanged()
        labels = MappingProxyType(
            {
                int(k): v[4:]
                for k, v in response["labels"].items()
                if v.startswith("KEY_") and v != "KEY_RESERVED" and int(k) > 0
            }
        )
        profile = ProfileCodec(labels).decode(package, response, size)
        return cls(
            package,
            response["user"],
            response["revision"],
            response["source"],
            response["target"],
            response["bound"],
            labels,
            profile,
        )

    def encode(self, profile: Profile, size: Size) -> bytes:
        payload = ProfileCodec(self.labels).encode(profile, size)
        return _encode(
            dict(
                action="put",
                package=self.package,
                user=self.user,
                revision=self.revision,
                **payload,
            )
        )


@dataclass(frozen=True, slots=True)
class ImportResult:
    name: str
    auto: bool


def _encode(request):
    data = (json.dumps(request, ensure_ascii=False) + "\n").encode()
    if len(data) >= 1024 * 1024:
        raise ValueError(_("This profile is too large. Shorten the recorded gestures."))
    return data


async def profile_request(serial: str, data: bytes) -> dict:
    proc = await open_device_process(
        serial,
        "shell",
        "-T",
        PROFILE_COMMAND,
        stdin=asyncio.subprocess.PIPE,
    )
    try:
        reply, errors = await asyncio.wait_for(proc.communicate(data), timeout=16)
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    if proc.returncode == 42:
        raise MissingImporter()
    if proc.returncode or not reply:
        logger.warning(
            "XtMapper importer on %s exited %s: %s",
            serial,
            proc.returncode,
            errors.decode(errors="replace"),
        )
        raise RuntimeError(_("Could not contact the XtMapper profile service. Restart Waydroid."))
    response = await asyncio.to_thread(json.loads, reply)
    if response.get("error") == "changed":
        raise ProfileChanged()
    if response.get("error"):
        raise RuntimeError(_("XtMapper could not read or validate this profile."))
    return response


class ProfileRepository:
    """Share one speculative read with F1, scoped to one device and foreground app."""

    def __init__(self, serial: str, request=profile_request):
        self._serial = serial
        self._request = request
        self._timer: asyncio.TimerHandle | None = None
        self._reading: asyncio.Task[Snapshot] | None = None
        self._pending: set[asyncio.Task[Snapshot]] = set()
        self._key: tuple[str, Size] | None = None

    def invalidate(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._reading:
            self._reading.cancel()
            self._reading = None
        self._key = None

    async def close(self):
        self.invalidate()
        # An invalidated read may still be reaping its ADB subprocess.
        if self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)

    def prefetch(self, package: str, size: Size):
        self.invalidate()
        self._timer = asyncio.get_running_loop().call_later(0.45, self._read, package, size)

    def _read(self, package: str, size: Size) -> asyncio.Task[Snapshot]:
        if not self._reading or self._key != (package, size):
            self.invalidate()
            self._key = package, size
            self._reading = asyncio.create_task(self._load(package, size))
            self._pending.add(self._reading)
            self._reading.add_done_callback(self._read_finished)
        return self._reading

    def _read_finished(self, task):
        # An unused background read should neither log an unhandled exception
        # nor leave a transient failure cached for the next F1.
        self._pending.discard(task)
        if (task.cancelled() or task.exception() is not None) and task is self._reading:
            self.invalidate()

    async def _load(self, package: str, size: Size) -> Snapshot:
        data = await self._request(self._serial, _encode(dict(action="get", package=package)))
        return await asyncio.to_thread(Snapshot.decode, package, data, size)

    async def load(self, package: str, size: Size) -> Snapshot:
        return await self._read(package, size)

    async def commit(self, payload: bytes) -> ImportResult:
        self.invalidate()
        response = await self._request(self._serial, payload)
        return ImportResult(name=response["name"], auto=response["auto"])
