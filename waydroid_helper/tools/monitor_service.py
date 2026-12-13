import errno
import logging
import os
import signal
import sys
import time
from pathlib import PurePosixPath

import dbus
import dbus.mainloop.glib
from gi.repository import GLib

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s - %(message)s",
    stream=sys.stdout,
)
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


class Monitor:
    def __init__(
        self,
        *,
        mount_interface=None,
        retry_interval: float = DEFAULT_RETRY_INTERVAL,
    ) -> None:
        self.session_owner = ""
        self._mount_service_owner: str | None = None
        self._mounts: list[tuple[str, str]] = []
        self._poll_source = 0
        self._frozen = False
        self._pending_unmounts: set[str] = set()
        self.current_user_id = ""
        self.retry_interval = retry_interval
        self.mounted_pairs: set[tuple[str, str]] = set()
        self.failed_pairs: dict[tuple[str, str], float] = {}
        if mount_interface is None:
            mount_object = dbus.SystemBus().get_object(
                "id.waydro.Mount",
                "/org/waydro/Mount",
                introspect=False,
                follow_name_owner_changes=True,
            )
            mount_interface = dbus.Interface(mount_object, "id.waydro.Mount")
        self.mount_interface = mount_interface

    def get_configured_mounts(self) -> list[tuple[str, str]]:
        raw_mounts = self.mount_interface.ListMounts()
        return [(str(source), str(target)) for source, target in raw_mounts]

    def _mount_pair(self, source: str, target: str, user_id: str) -> bool:
        uid = os.getuid()
        gid = os.getgid()
        try:
            logging.info(f"Mounting {source} to {target} for user {user_id}")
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

    def _unmount_pending(self) -> None:
        for target in sorted(self._pending_unmounts):
            try:
                result = self.mount_interface.Unmount(target)
                if int(result["returncode"]) == 0:
                    logging.info("Unmounted %s", target)
                    self._pending_unmounts.remove(target)
                else:
                    logging.error("Unmounting %s failed: %s", target, result["stderr"])
            except Exception as error:
                logging.error("Unmounting %s failed: %s", target, error)

    def sync_mounts_for_user(self, user_id: str, mounts: list[tuple[str, str]]) -> None:
        configured = {
            (source, target)
            for source, target in mounts
            if extract_android_user_id(target) == user_id
            and target not in self._pending_unmounts
        }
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

    def _clear_user(self) -> None:
        if self.current_user_id:
            self._pending_unmounts.update(
                target
                for _, target in self._mounts
                if extract_android_user_id(target) == self.current_user_id
            )
            self._unmount_pending()
        self._frozen = False
        self.current_user_id = ""
        self.mounted_pairs.clear()
        self.failed_pairs.clear()

    def _check_container(self) -> None:
        # A container-only stop can leave the session name owned. An empty
        # user by itself also occurs during boot, freeze and transient errors.
        container = dbus.SystemBus().get_object(
            "id.waydro.Container", "/ContainerManager", introspect=False
        )
        session = container.GetSession(
            dbus_interface="id.waydro.ContainerManager", timeout=2
        )
        self._frozen = session.get("state") == "FROZEN"
        if not session or session.get("state") == "STOPPED":
            self._clear_user()

    def sync_current_user(self) -> None:
        mounts = self._mounts
        if self._pending_unmounts:
            # BindMount reuses healthy host mounts, even ones that predate
            # Android's storage view. Finish detaching them before remounting.
            self._unmount_pending()
        if not mounts:
            # Removing a configuration already unmounts its target in the service.
            self._clear_user()
            return

        if self._frozen:
            # GetCurrentUser also checks the container. Only do one check per
            # poll while waiting for it to thaw.
            self._check_container()
            if self._frozen or not self.current_user_id:
                return
        user_id = str(self.mount_interface.GetCurrentUser() or "").strip()
        if not user_id:
            if self.current_user_id:
                self._check_container()
            return
        if user_id != self.current_user_id:
            logging.info(
                "Android user changed from %r to %r", self.current_user_id, user_id
            )
            self._clear_user()
            self.current_user_id = user_id

        self.sync_mounts_for_user(user_id, mounts)

    def _poll_user(self) -> bool:
        try:
            self.sync_current_user()
        except Exception:
            logging.exception("Could not synchronize Waydroid shared folders")
        return GLib.SOURCE_CONTINUE

    def _cancel_poll(self) -> None:
        if self._poll_source:
            GLib.source_remove(self._poll_source)
            self._poll_source = 0

    def _retry_refresh(self) -> bool:
        self._poll_source = 0
        self._refresh_mounts()
        return GLib.SOURCE_REMOVE

    def _refresh_mounts(self) -> None:
        if not self.session_owner:
            return
        self._cancel_poll()
        try:
            self._mounts = self.get_configured_mounts()
        except dbus.DBusException as error:
            # A failed read must not be mistaken for an empty configuration.
            logging.error("Could not load shared folders: %s", error)
            self._poll_source = GLib.timeout_add_seconds(5, self._retry_refresh)
            return
        # Forget removed mounts even if Android is frozen during the edit.
        self.mounted_pairs.intersection_update(self._mounts)
        self._pending_unmounts.intersection_update(target for _, target in self._mounts)
        self._poll_user()
        if self._mounts:
            # The name can appear before Android boots. Only the Android user
            # check and mount retries need a timer, and only if we have shares.
            self._poll_source = GLib.timeout_add(1000, self._poll_user)

    def _mounts_changed(self, uid: int) -> None:
        if uid == os.getuid():
            self._refresh_mounts()

    def _mount_service_changed(self, owner: str) -> None:
        previous = self._mount_service_owner
        self._mount_service_owner = owner
        if previous is not None and owner and owner != previous:
            # A replacement service may have lost bindfs processes or signals.
            self.mounted_pairs.clear()
            self.failed_pairs.clear()
            self._refresh_mounts()

    def _session_owner_changed(self, owner: str) -> None:
        if owner == self.session_owner:
            return
        # A replacement owner starts a new session even for the same Android UID.
        self._cancel_poll()
        if self.session_owner:
            logging.info("Waydroid session %s ended", self.session_owner)
            self._clear_user()
            self._mounts = []
        self.session_owner = owner
        if owner:
            logging.info("Waydroid session %s started", owner)
            self._refresh_mounts()

    def start(self) -> None:
        loop = GLib.MainLoop()
        # Subscribe before the initial snapshot so a concurrent edit isn't lost.
        changes = self.mount_interface.connect_to_signal(
            "MountsChanged", self._mounts_changed
        )
        service_watch = dbus.SystemBus().watch_name_owner(
            "id.waydro.Mount", self._mount_service_changed
        )
        # The watch also reports an owner that was present at startup. Serialize
        # polling, owner changes and shutdown on the same main context.
        watch = dbus.SessionBus().watch_name_owner(
            "id.waydro.Session", self._session_owner_changed
        )
        for signum in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, loop.quit)
        try:
            loop.run()
        finally:
            watch.cancel()
            service_watch.cancel()
            changes.remove()
            self._session_owner_changed("")


def start():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    Monitor().start()
