import ctypes
import ctypes.util
import errno
import logging
import os
import select
import signal
import struct
import sys
import threading
import time
from enum import IntEnum
from pathlib import PurePosixPath
from types import FrameType
from typing import final

import dbus

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s - %(message)s",
    stream=sys.stdout,
)
IN_MODIFY = 0x00000002
EVENT_SIZE = struct.calcsize("iIII")
DEFAULT_RETRY_INTERVAL = 30.0


def extract_android_user_id(path: str) -> str | None:
    """Return the numeric Android user ID under waydroid/data/media/<uid>/..."""
    if not path or "\0" in path:
        return None
    parts = PurePosixPath(os.path.abspath(path)).parts
    for idx in range(2, len(parts) - 4):
        if parts[idx : idx + 3] == ("waydroid", "data", "media"):
            candidate = parts[idx + 3]
            if candidate.isascii() and candidate.isdigit():
                return candidate
    return None


@final
class InotifyEvent(ctypes.Structure):
    _fields_ = [
        ("wd", ctypes.c_int),
        ("mask", ctypes.c_uint32),
        ("cookie", ctypes.c_uint32),
        ("len", ctypes.c_uint32),
    ]


class Monitor:
    def __init__(
        self,
        filename: str = "/var/lib/waydroid/waydroid.log",
        *,
        mount_interface=None,
        retry_interval: float = DEFAULT_RETRY_INTERVAL,
    ) -> None:
        self.filename: str = filename
        self.inotify_fd: int = -1
        self.file_fd: int = -1
        self.watch_fd: int = -1
        self.libc: ctypes.CDLL = ctypes.CDLL(ctypes.util.find_library("c"))
        self.running: bool = True
        self.pipe_r: int
        self.pipe_w: int
        self.pipe_r, self.pipe_w = os.pipe()
        self.current_state: str = ""
        self.current_user_id: str = ""
        self.monitor_thread: threading.Thread | None = None
        self.stop_thread_event = threading.Event()
        self.retry_interval: float = retry_interval
        self.mounted_pairs: set[tuple[str, str]] = set()
        self.failed_pairs: dict[tuple[str, str], float] = {}
        self._dbus_lock = threading.Lock()
        if mount_interface is not None:
            self.system_bus = None
            self.mount_object = None
            self.mount_interface = mount_interface
        else:
            self.system_bus = dbus.SystemBus()
            self.mount_object = self.system_bus.get_object(
                "id.waydro.Mount", "/org/waydro/Mount"
            )
            self.mount_interface = dbus.Interface(self.mount_object, "id.waydro.Mount")

    def get_configured_mounts(self) -> list[tuple[str, str]]:
        try:
            with self._dbus_lock:
                raw_mounts = self.mount_interface.ListMounts()
            return [(str(source), str(target)) for source, target in raw_mounts]
        except Exception as e:
            logging.error(f"Failed to list configured mounts via dbus: {e}")
            return []

    def get_mount_pairs_for_user(self, user_id: str) -> list[tuple[str, str]]:
        if not user_id:
            return []
        pairs: list[tuple[str, str]] = []
        for source, target in self.get_configured_mounts():
            if source and target and extract_android_user_id(target) == user_id:
                pairs.append((source, target))
        return pairs

    def _mount_pair(self, source: str, target: str, user_id: str) -> bool:
        uid = os.getuid()
        gid = os.getgid()
        try:
            logging.info(f"Mounting {source} to {target} for user {user_id}")
            with self._dbus_lock:
                result = self.mount_interface.BindMount(
                    source, target, dbus.UInt32(uid), dbus.UInt32(gid)
                )
            if int(result["returncode"]) == 0:
                logging.info(f"mount {source} to {target} succeeded")
                self.mounted_pairs.add((source, target))
                self.failed_pairs.pop((source, target), None)
                return True
            logging.error(f"mount {source} to {target} failed {result['stderr']}")
        except Exception as e:
            logging.error(f"Mount error for {source} -> {target}: {e}")
        self.failed_pairs[(source, target)] = time.monotonic()
        return False

    def unmount_for_user(self, user_id: str) -> None:
        try:
            pairs = self.get_mount_pairs_for_user(user_id)
            for source, target in pairs:
                logging.info(f"Unmounting {target} for user {user_id}")
                try:
                    with self._dbus_lock:
                        result = self.mount_interface.Unmount(target)
                    if int(result["returncode"]) == 0:
                        logging.info(f"unmount {target} succeeded")
                    else:
                        logging.error(f"unmount {target} failed {result['stderr']}")
                except Exception as e:
                    logging.error(f"Unmount error for {target}: {e}")
                finally:
                    self.mounted_pairs.discard((source, target))
                    self.failed_pairs.pop((source, target), None)
        except Exception as e:
            logging.error(f"Unmount error: {e}")

    def mount_for_user(self, user_id: str) -> None:
        try:
            pairs = self.get_mount_pairs_for_user(user_id)
            for source, target in pairs:
                self._mount_pair(source, target, user_id)
        except Exception as e:
            logging.error(f"Mount error: {e}")

    def sync_mounts_for_user(self, user_id: str) -> None:
        configured = set(self.get_mount_pairs_for_user(user_id))
        self.mounted_pairs &= configured
        for pair in tuple(self.mounted_pairs):
            try:
                os.stat(pair[1])
            except OSError as error:
                if error.errno == errno.ENOTCONN:
                    self.mounted_pairs.remove(pair)
        for stale in list(self.failed_pairs):
            if stale not in configured:
                del self.failed_pairs[stale]

        now = time.monotonic()
        for source, target in sorted(configured - self.mounted_pairs):
            last_fail = self.failed_pairs.get((source, target))
            if last_fail is not None and (now - last_fail) < self.retry_interval:
                continue
            self._mount_pair(source, target, user_id)

    def get_current_user_via_dbus(self) -> str | None:
        try:
            with self._dbus_lock:
                result = self.mount_interface.GetCurrentUser()
            if result and str(result).strip():
                return str(result).strip()
            return None
        except Exception as e:
            logging.error(f"Failed to get current user via dbus: {e}")
            return None

    def user_monitor_thread(self) -> None:
        logging.info("User monitor thread started")
        while not self.stop_thread_event.is_set():
            try:
                user_id = self.get_current_user_via_dbus()
                if user_id and user_id != self.current_user_id:
                    logging.info(
                        f"User ID changed from '{self.current_user_id}' to '{user_id}'"
                    )
                    if self.current_user_id:
                        self.unmount_for_user(self.current_user_id)
                    self.current_user_id = user_id
                    self.mounted_pairs.clear()
                    self.failed_pairs.clear()
                    self.unmount_for_user(user_id)
                    self.mount_for_user(user_id)
                elif user_id and user_id == self.current_user_id:
                    self.sync_mounts_for_user(user_id)
            except Exception as e:
                logging.error(f"Error in user monitor thread: {e}")
            self.stop_thread_event.wait(1)

        logging.info("User monitor thread stopped")

    def stop_monitor_thread(self) -> None:
        if self.monitor_thread and self.monitor_thread.is_alive():
            logging.info("Stopping user monitor thread...")
            self.stop_thread_event.set()
            self.monitor_thread.join(timeout=3)
            if self.monitor_thread.is_alive():
                logging.warning("User monitor thread did not stop in time")
            else:
                logging.info("User monitor thread stopped successfully")
        if self.current_user_id:
            logging.info(f"Unmounting directories for user {self.current_user_id}")
            self.unmount_for_user(self.current_user_id)
            self.current_user_id = ""
        self.mounted_pairs.clear()
        self.failed_pairs.clear()
        self.monitor_thread = None
        self.stop_thread_event.clear()

    def start_monitor_thread(self) -> None:
        self.stop_monitor_thread()
        self.current_user_id = ""
        self.stop_thread_event.clear()
        self.monitor_thread = threading.Thread(
            target=self.user_monitor_thread, daemon=True
        )
        self.monitor_thread.start()
        logging.info("User monitor thread started")

    def check_new_content(self) -> None:
        leftover = ""
        while True:
            data = os.read(self.file_fd, 4096)
            if not data:
                break
            content = leftover + data.decode("utf-8", errors="ignore")
            lines = content.split("\n")
            leftover = lines[-1]
            for line in lines[:-1]:
                if "STOPPED" in line:
                    if self.current_state != "STOPPED":
                        logging.info("Status changed to STOPPED")
                        self.current_state = "STOPPED"
                        self.stop_monitor_thread()
                elif "RUNNING" in line:
                    if self.current_state != "RUNNING":
                        logging.info("Status changed to RUNNING")
                        self.current_state = "RUNNING"
                        self.start_monitor_thread()

    def cleanup(self, signum: int | IntEnum, frame: FrameType | None) -> None:
        self.running = False
        self.stop_monitor_thread()
        try:
            os.write(self.pipe_w, b"x")
        except OSError:
            pass

    def final_cleanup(self) -> None:
        if self.watch_fd >= 0 and self.inotify_fd >= 0:
            try:
                self.libc.inotify_rm_watch(self.inotify_fd, self.watch_fd)
            except Exception:
                pass

        for fd in [self.inotify_fd, self.file_fd, self.pipe_r, self.pipe_w]:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

        logging.info("Cleanup completed")
        sys.exit(0)

    def start(self) -> int:
        signal.signal(signal.SIGTERM, self.cleanup)
        signal.signal(signal.SIGINT, self.cleanup)

        self.inotify_fd = self.libc.inotify_init()
        if self.inotify_fd < 0:
            logging.error("inotify_init failed")
            return 1

        try:
            self.file_fd = os.open(self.filename, os.O_RDONLY)
        except OSError as e:
            logging.error(f"failed to open file: {e}")
            return 1

        os.lseek(self.file_fd, 0, os.SEEK_END)

        self.watch_fd = self.libc.inotify_add_watch(
            self.inotify_fd, self.filename.encode(), IN_MODIFY
        )
        if self.watch_fd < 0:
            logging.error("inotify_add_watch failed")
            return 1

        logging.info(f"Start monitoring file: {self.filename}")

        if self.get_current_user_via_dbus():
            logging.info("Waydroid session already running; starting user monitor thread")
            self.current_state = "RUNNING"
            self.start_monitor_thread()

        try:
            while self.running:
                ready, _, _ = select.select([self.inotify_fd, self.pipe_r], [], [], 1.0)
                if not self.running:
                    break
                if ready:
                    for fd in ready:
                        if fd == self.inotify_fd:
                            event_data = os.read(self.inotify_fd, EVENT_SIZE + 16)
                            event = InotifyEvent.from_buffer_copy(
                                event_data[:EVENT_SIZE]
                            )
                            if event.mask & IN_MODIFY:
                                self.check_new_content()
                        elif fd == self.pipe_r:
                            os.read(self.pipe_r, 1)
                            break

        except Exception as e:
            logging.error(f"Monitoring error: {e}")
        finally:
            self.final_cleanup()
        return 0


def start():
    monitor = Monitor()
    monitor.start()
