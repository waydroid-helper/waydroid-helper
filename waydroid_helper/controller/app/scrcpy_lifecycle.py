"""Own deployment, handshake, and recovery for one mapping window."""

from __future__ import annotations

import asyncio
import fcntl
from collections.abc import Callable
from contextlib import suppress
from gettext import gettext as _
from ipaddress import IPv4Address

from waydroid_helper.controller.core.server import Server
from waydroid_helper.models import SessionState
from waydroid_helper.sdk import WaydroidSDK
from waydroid_helper.util import AdbHelper, SubprocessJob, logger
from waydroid_helper.util.host import host_data_dir


RETRY_DELAYS = (0.5, 1, 2)
STABLE_CONNECTION_SECONDS = 5


class ScrcpyLifecycleService:
    def __init__(
        self,
        server: Server,
        adb_helper: AdbHelper,
        *,
        display: str | None = None,
        on_unauthorized: Callable[[], None],
        on_authorization_finished: Callable[[], None],
        on_unavailable: Callable[[str], None],
    ) -> None:
        self.server = server
        self.adb_helper = adb_helper
        self.sdk = WaydroidSDK()
        self.display = display
        self.on_unauthorized = on_unauthorized
        self.on_authorization_finished = on_authorization_finished
        self.on_unavailable = on_unavailable
        self.task: asyncio.Task | None = None

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run())

    async def _run(self):
        remaining_delays = iter(RETRY_DELAYS)
        while True:
            try:
                session = await self.sdk.get_session_info()
                if (
                    session.state != SessionState.RUNNING or not session.ip_address
                    or (self.display is not None and session.wayland_display != self.display)
                ):
                    raise ConnectionError("Waydroid session is unavailable")
                self.display = session.wayland_display
                self.adb_helper.serial = f"{IPv4Address(session.ip_address)}:5555"
                try:
                    await self.adb_helper.wait_for_authorization(
                        on_unauthorized=self.on_unauthorized
                    )
                finally:
                    self.on_authorization_finished()
                directory = host_data_dir() / "waydroid-helper"
                directory.mkdir(parents=True, exist_ok=True)
                with (directory / f"input-{session.ip_address}.lock").open("a") as lease:
                    try:
                        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        self.on_unavailable(_("Android input is already in use by another mapping window."))
                        return
                    if await self._try_control() >= STABLE_CONNECTION_SECONDS:
                        remaining_delays = iter(RETRY_DELAYS)
            except Exception as error:
                logger.warning("Waydroid input setup: %s", error)

            delay = next(remaining_delays, None)
            if delay is None:
                self.on_unavailable(_("Could not connect the Android input controls over ADB."))
                return
            await asyncio.sleep(delay)

    async def _try_control(self) -> float:
        adb = self.adb_helper
        scid, socket_name = adb.generate_scid()
        path = f"/data/local/tmp/waydroid-helper-scrcpy-{scid}.jar"
        deployed = reverse = False
        ready_at = None
        job = None
        phase = "listen"
        try:
            async with asyncio.timeout(28):
                port = await self.server.listen(scid)
                phase = "deploy scrcpy-server"
                deployed = True
                await adb.push_scrcpy_server(path)
                phase = "set up adb reverse"
                reverse = True
                await adb.reverse_tunnel(socket_name, port)
                phase = "start scrcpy-server"
                job = await adb.start_scrcpy_server(scid, path)
                phase = "control handshake"
                await self._wait_for_handshake(job)
                if not self.server.handshake_event.is_set():
                    raise ConnectionError(self.server.disconnect_reason)
            ready_at = asyncio.get_running_loop().time()
            self.server.activate()
            ended = asyncio.create_task(self.server.disconnected_event.wait())
            try:
                await asyncio.wait((ended, job.task()), return_when=asyncio.FIRST_COMPLETED)
                if job.done():
                    self.server.disconnect_reason = self._exit_reason(job)
            finally:
                ended.cancel()
                await asyncio.gather(ended, return_exceptions=True)
        except Exception as error:
            detail = str(error) or type(error).__name__
            if job is not None and job.stderr_text().strip() and not job.done():
                detail = f"{detail}: {job.stderr_text().strip()}"
            logger.warning("Control session %s, %s: %s", scid, phase, detail)
        finally:
            connected_for = asyncio.get_running_loop().time() - ready_at if ready_at is not None else 0
            await self.server.close()
            if job is not None:
                await self._stop_job(job)
            if reverse:
                await self._remove(adb.remove_reverse_tunnel(socket_name))
            if deployed and ready_at is None:
                await self._remove(adb.remove_scrcpy_server(path))
        return connected_for

    async def _wait_for_handshake(self, job):
        ready = asyncio.create_task(self.server.handshake_event.wait())
        closed = asyncio.create_task(self.server.disconnected_event.wait())
        try:
            done, _ = await asyncio.wait(
                (ready, closed, job.task()), timeout=10,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if job.done():
                raise ConnectionError(self._exit_reason(job))
            if closed in done or self.server.disconnect_reason:
                raise ConnectionError(self.server.disconnect_reason)
            if ready not in done or not self.server.handshake_event.is_set():
                raise TimeoutError("scrcpy-server did not send its handshake")
        finally:
            ready.cancel()
            closed.cancel()
            await asyncio.gather(ready, closed, return_exceptions=True)

    @staticmethod
    def _exit_reason(job):
        result = job.task().result()
        output = result["stderr"].strip() or result["stdout"].strip()
        return f"scrcpy-server exited ({result['returncode']})" + (f": {output}" if output else "")

    @staticmethod
    async def _stop_job(job: SubprocessJob):
        try:
            await job.wait(timeout=0.5)
        except TimeoutError:
            with suppress(ProcessLookupError):
                job.process.kill()
            with suppress(TimeoutError):
                await job.wait(timeout=2)
        except OSError as error:
            logger.debug("Could not reap scrcpy-server: %s", error)

    @staticmethod
    async def _remove(operation):
        try:
            await operation
        except Exception as error:
            logger.debug("ADB control cleanup: %s", error)

    async def close(self):
        if self.task is not None and not self.task.done():
            await self.server.wait_reset()
            if not self.task.cancelling():
                self.task.cancel()
            await asyncio.shield(asyncio.gather(self.task, return_exceptions=True))
