import asyncio
import secrets
from collections.abc import Callable
from pathlib import Path

from waydroid_helper.util.host import package_data_dir
from waydroid_helper.util.log import logger
from waydroid_helper.util.subprocess_manager import SubprocessError, SubprocessJob, SubprocessManager

SCRCPY_VERSION = "3.3.1"
ADB_TIMEOUT = 5

# The launcher supplies PKGDATADIR in packaged builds. Source-tree callers
# can locate the bundled server relative to this module without a launcher.
SCRCPY_SERVER_PATH_ON_PC = str(
    package_data_dir(fallback=Path(__file__).resolve().parents[2])
    / "waydroid_helper/controller/third_party/scrcpy-server"
)


def _device_argv(serial: str, *args: str) -> list[str]:
    # Pin every command to the caller's device, even when multiple windows
    # share an ADB server or the active session changes during a recording.
    return ["adb", "-s", serial, *args]


async def device_command(serial: str, *args: str, timeout: float = 30) -> bytes:
    """Run a finite device operation, preserving binary output such as PNG data."""
    code, out, err = await SubprocessManager().run_bytes(
        _device_argv(serial, *args), timeout=timeout,
    )
    if code:
        # Some adb commands (including package installation) report errors on stdout.
        detail = err.decode(errors="replace").strip() or out.decode(errors="replace").strip()
        raise RuntimeError(detail or f"ADB exited with status {code} for {serial}")
    return out


async def open_device_process(
    serial: str,
    *args: str,
    stdin: int | None = None,
    stderr: int = asyncio.subprocess.PIPE,
) -> asyncio.subprocess.Process:
    """Open a device stream whose protocol determines how the caller closes it."""
    return await SubprocessManager().spawn(
        _device_argv(serial, *args), stdin=stdin, stderr=stderr,
    )


class AdbHelper:
    def __init__(self):
        self.sm = SubprocessManager()
        self.serial = ""

    async def _transport_state(self) -> str:
        result = await self.sm.submit(["adb", "devices"], timeout=ADB_TIMEOUT)
        for line in result["stdout"].splitlines():
            fields = line.split()
            if len(fields) >= 2 and fields[0] == self.serial:
                return fields[1]
        return "missing"

    async def connect(self) -> bool:
        """Connects to the ADB device using the configured serial."""
        logger.info(f"Connecting to ADB device: {self.serial}")
        try:
            result = await self.sm.submit(["adb", "connect", self.serial], timeout=ADB_TIMEOUT)
            output = result["stdout"]
            success_messages = ("connected to ", "already connected to ")
            if output.lower().startswith(success_messages):
                # After a container restart the TCP address can be registered
                # with the ADB server while its old transport remains offline.
                # Reconnect only this offline endpoint. A live transport may
                # already carry another client's shell or reverse tunnel.
                if await self._transport_state() == "offline":
                    logger.info("Reconnecting offline ADB transport %s", self.serial)
                    await self.sm.submit(["adb", "disconnect", self.serial], timeout=ADB_TIMEOUT)
                    result = await self.sm.submit(["adb", "connect", self.serial], timeout=ADB_TIMEOUT)
                    output = result["stdout"]
            if output.lower().startswith(success_messages):
                logger.info(f"Successfully connected to {self.serial}")
                return True
            else:
                logger.warning(f"ADB connect output: {output}")
                return False
        except Exception as e:
            logger.error(f"Failed to connect to ADB device {self.serial}: {e}")
            return False

    async def wait_for_authorization(self, *, on_unauthorized: Callable[[], None] | None = None):
        """Wait for this guest's adbd and notify once if Android requests approval."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30
        previous = None
        while True:
            try:
                state = await self._transport_state()
            except (SubprocessError, TimeoutError) as error:
                # Waydroid may be starting the same host adb server. One client
                # can lose the bind race even though the winner will be ready
                # shortly. Keep the original error if the server never appears.
                if loop.time() >= deadline:
                    raise
                if previous != "server-unavailable":
                    logger.warning("Waiting for ADB server for %s: %s", self.serial, error)
                    previous = "server-unavailable"
                await asyncio.sleep(1)
                continue
            if state != previous:
                logger.info("ADB transport %s: %s", self.serial, state)
                previous = state
            if state == "device":
                return
            if state == "unauthorized":
                # Android owns the RSA decision. Leave the connection intact
                # while the user interacts with SystemUI over the Wayland seat.
                # A human response must not consume the transport retry budget.
                if on_unauthorized is not None:
                    on_unauthorized()
                    on_unauthorized = None
                deadline = loop.time() + 30
            elif loop.time() >= deadline:
                raise TimeoutError(f"ADB {self.serial}: {state}")
            else:
                await self.connect()
            await asyncio.sleep(1)

    async def read_input_windows(self) -> str:
        """Read one hit-test snapshot from this instance, only at pinch start."""
        out = await device_command(self.serial, "shell", "dumpsys", "-t", "1", "input", timeout=2)
        return out.decode(errors="replace")

    async def push_scrcpy_server(self, path: str) -> None:
        await self.sm.submit(
            _device_argv(self.serial, "push", SCRCPY_SERVER_PATH_ON_PC, path), timeout=ADB_TIMEOUT,
        )

    async def reverse_tunnel(self, socket_name: str, port: int) -> None:
        await self.sm.submit(
            _device_argv(self.serial, "reverse", f"localabstract:{socket_name}", f"tcp:{port}"),
            timeout=ADB_TIMEOUT,
        )

    async def remove_reverse_tunnel(self, socket_name: str) -> None:
        await self.sm.submit(
            _device_argv(self.serial, "reverse", "--remove", f"localabstract:{socket_name}"), timeout=2,
        )

    async def remove_scrcpy_server(self, path: str) -> None:
        await self.sm.submit(_device_argv(self.serial, "shell", "-T", "rm", "-f", path), timeout=2)

    async def start_scrcpy_server(self, scid: str, path: str) -> SubprocessJob:
        return await self.sm.start(_device_argv(
            self.serial, "shell", "-T", f"CLASSPATH={path}", "app_process", "/",
            "com.genymobile.scrcpy.Server", SCRCPY_VERSION, f"scid={scid}", "log_level=info",
            "video=false", "audio=false", "control=true", "clipboard_autosync=false",
            "send_device_meta=false",
        ))

    def generate_scid(self) -> tuple[str, str]:
        scid_int = secrets.randbelow(0x7FFFFFFF)
        scid = f"{scid_int:08x}"
        socket_name = f"scrcpy_{scid}"
        logger.info(f"Generated SCID (hex): {scid}, socket name: {socket_name}")
        return scid, socket_name 
