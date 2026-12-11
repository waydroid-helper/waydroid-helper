import asyncio
import os
import secrets
import shlex
from collections.abc import Callable

from waydroid_helper.util.host import adb_environment
from waydroid_helper.util.log import logger
from waydroid_helper.util.subprocess_manager import SubprocessError, SubprocessJob, SubprocessManager

SCRCPY_VERSION = "3.3.1"
ADB_TIMEOUT = 5

# Get the correct path for scrcpy-server, handling both normal and AppImage environments
def _get_scrcpy_server_path() -> str:
    # In AppImage environment, use PKGDATADIR
    pkgdatadir = os.environ.get('PKGDATADIR')
    if pkgdatadir:
        return os.path.join(pkgdatadir, "waydroid_helper/controller/third_party/scrcpy-server")

    # Fallback to relative path for normal installation
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "../controller/third_party/scrcpy-server",
    )

SCRCPY_SERVER_PATH_ON_PC = _get_scrcpy_server_path()


class AdbHelper:
    def __init__(self):
        self.sm = SubprocessManager()
        self.serial = ""

    async def connect(self) -> bool:
        """Connects to the ADB device using the configured serial."""
        logger.info(f"Connecting to ADB device: {self.serial}")
        try:
            result = await self.sm.submit(f"adb connect {self.serial}", timeout=ADB_TIMEOUT).get()
            output = result["stdout"]
            success_messages = ("connected to ", "already connected to ")
            if output.lower().startswith(success_messages):
                # After a container restart the TCP address can be registered
                # with the ADB server while its old transport remains offline.
                # Reconnect only this offline endpoint. A live transport may
                # already carry another client's shell or reverse tunnel.
                devices = await self.sm.submit("adb devices", timeout=ADB_TIMEOUT).get()
                if any(
                    row.split() == [self.serial, "offline"]
                    for row in devices["stdout"].splitlines()
                ):
                    logger.info("Reconnecting offline ADB transport %s", self.serial)
                    await self.sm.submit(f"adb disconnect {self.serial}", timeout=ADB_TIMEOUT).get()
                    result = await self.sm.submit(f"adb connect {self.serial}", timeout=ADB_TIMEOUT).get()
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
                result = await self.sm.submit("adb devices", timeout=ADB_TIMEOUT).get()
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
            state = next((fields[1] for line in result["stdout"].splitlines()
                          if len(fields := line.split()) >= 2 and fields[0] == self.serial), "missing")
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
        proc = await asyncio.create_subprocess_exec(
            "adb", "-s", self.serial, "shell", "dumpsys", "-t", "1", "input",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=adb_environment(),
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=2)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode:
            raise RuntimeError(err.decode(errors="replace").strip() or "Android input dump failed")
        return out.decode(errors="replace")

    async def push_scrcpy_server(self, path: str) -> None:
        await self.sm.submit(
            shlex.join(["adb", "-s", self.serial, "push", SCRCPY_SERVER_PATH_ON_PC, path]),
            timeout=ADB_TIMEOUT,
        ).get()

    async def reverse_tunnel(self, socket_name: str, port: int) -> None:
        await self.sm.submit(
            f"adb -s {self.serial} reverse localabstract:{socket_name} tcp:{port}",
            timeout=ADB_TIMEOUT,
        ).get()

    async def remove_reverse_tunnel(self, socket_name: str) -> None:
        await self.sm.submit(
            f"adb -s {self.serial} reverse --remove localabstract:{socket_name}", timeout=2
        ).get()

    async def remove_scrcpy_server(self, path: str) -> None:
        await self.sm.submit(f"adb -s {self.serial} shell -T rm -f {path}", timeout=2).get()

    async def start_scrcpy_server(self, scid: str, path: str) -> SubprocessJob:
        return await self.sm.start(
            f"adb -s {self.serial} shell -T CLASSPATH={path} app_process / com.genymobile.scrcpy.Server "
            f"{SCRCPY_VERSION} scid={scid} log_level=info video=false audio=false control=true "
            "clipboard_autosync=false send_device_meta=false"
        )

    def generate_scid(self) -> tuple[str, str]:
        scid_int = secrets.randbelow(0x7FFFFFFF)
        scid = f"{scid_int:08x}"
        socket_name = f"scrcpy_{scid}"
        logger.info(f"Generated SCID (hex): {scid}, socket name: {socket_name}")
        return scid, socket_name 
