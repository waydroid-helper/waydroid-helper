import errno
import json
import os
import pwd
import re
import select
import signal
import stat
import subprocess
import tempfile
from pathlib import PurePosixPath
from typing import Callable, final

import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

import dbus

DEFAULT_CONFIG_DIR = "/var/lib/waydroid-helper/mounts"
POLKIT_ACTION_ID = "com.jaoushingan.WaydroidHelper.mount"
MOUNTINFO_PATH = "/proc/self/mountinfo"
BINDFS_FSTYPE = "fuse.bindfs"
FORBIDDEN_SYSTEM_PREFIXES = (
    "/proc",
    "/sys",
    "/dev",
    "/etc",
    "/root",
    "/boot",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
)


@final
class MountError(dbus.DBusException):
    _dbus_error_name = "id.waydro.MountError"


def _is_forbidden_path(path: str) -> bool:
    if path == "/":
        return True
    for prefix in FORBIDDEN_SYSTEM_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _is_subpath(child: str, parent: str) -> bool:
    if child == parent:
        return True
    normalized = parent.rstrip("/")
    if not normalized:
        return child.startswith("/")
    return child.startswith(normalized + "/")


def extract_waydroid_media_parts(
    target: str,
) -> tuple[str, str, tuple[str, ...]] | None:
    """Return (xdg_data_dir, android_uid, relative_parts) for a Waydroid media target."""
    if not target or "\0" in target or not target.startswith("/"):
        return None
    parts = PurePosixPath(target).parts
    # Minimum structure: ('/', '<dir>', ..., 'waydroid', 'data', 'media', '<uid>', '<subdir>')
    for idx in range(2, len(parts) - 4):
        if parts[idx : idx + 3] == ("waydroid", "data", "media"):
            android_uid = parts[idx + 3]
            rel_parts = parts[idx + 4 :]
            if (
                android_uid.isascii()
                and android_uid.isdigit()
                and rel_parts
                and all(p not in ("", ".", "..") for p in rel_parts)
            ):
                prefix_dir = str(PurePosixPath(*parts[:idx]))
                return prefix_dir, android_uid, rel_parts
    return None


def _open_dir_nofollow(path: str) -> tuple[int, os.stat_result]:
    """Open an absolute canonical directory path without following any symlinks."""
    if not path or "\0" in path or not path.startswith("/"):
        raise MountError(f"Invalid directory path: {path}")
    parts = PurePosixPath(path).parts
    if any(p in (".", "..") for p in parts[1:]):
        raise MountError(f"Path must be canonical: {path}")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    fd = os.open("/", flags)
    try:
        for component in parts[1:]:
            next_fd = os.open(component, flags | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise MountError(f"Not a directory: {path}")
        return fd, st
    except BaseException:
        os.close(fd)
        raise


def _open_mount_target_nofollow(path: str) -> tuple[int, int]:
    """Open (parent_fd, target_fd) along a canonical path without following symlinks.

    Uses O_PATH so stale FUSE mounts can still be pinned without invoking FUSE open().
    """
    if not path or "\0" in path or not path.startswith("/"):
        raise MountError(f"Invalid directory path: {path}")
    parts = PurePosixPath(path).parts
    if len(parts) < 2 or any(p in (".", "..") for p in parts[1:]):
        raise MountError(f"Path must be canonical: {path}")

    flags = os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC
    parent_fd = os.open("/", flags)
    try:
        for component in parts[1:-1]:
            next_fd = os.open(component, flags | os.O_NOFOLLOW, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = next_fd
        target_fd = os.open(parts[-1], flags | os.O_NOFOLLOW, dir_fd=parent_fd)
        return parent_fd, target_fd
    except BaseException:
        os.close(parent_fd)
        raise


def _get_fd_mnt_id(fd: int) -> int:
    try:
        with open(f"/proc/self/fdinfo/{fd}", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("mnt_id:"):
                    return int(line.split(":", 1)[1].strip())
    except (OSError, ValueError) as e:
        raise MountError(f"Failed to inspect mount ID for file descriptor: {e}") from e
    raise MountError("Mount ID missing from /proc/self/fdinfo")


def _unescape_mountinfo_field(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


def _parse_mountinfo(
    mountinfo_path: str = MOUNTINFO_PATH,
) -> list[tuple[int, str, str, str]]:
    entries: list[tuple[int, str, str, str]] = []
    try:
        with open(mountinfo_path, "r", encoding="utf-8", errors="surrogateescape") as f:
            for line in f:
                left, sep, right = line.rstrip("\n").partition(" - ")
                if not sep:
                    continue
                left_fields = left.split(" ")
                right_fields = right.split(" ")
                if len(left_fields) < 5 or len(right_fields) < 2:
                    continue
                try:
                    mnt_id = int(left_fields[0])
                except ValueError:
                    continue
                mount_point = _unescape_mountinfo_field(left_fields[4])
                fstype = _unescape_mountinfo_field(right_fields[0])
                mount_source = _unescape_mountinfo_field(right_fields[1])
                entries.append((mnt_id, mount_point, fstype, mount_source))
    except OSError as e:
        raise MountError(f"Failed to read mount table: {e}") from e
    return entries


def _get_top_mount(
    target: str, mountinfo_path: str = MOUNTINFO_PATH
) -> tuple[str, str] | None:
    result: tuple[str, str] | None = None
    for _mnt_id, mount_point, fstype, mount_source in _parse_mountinfo(mountinfo_path):
        if mount_point == target:
            result = (fstype, mount_source)
    return result


def _get_mount_by_id(
    mnt_id: int, mountinfo_path: str = MOUNTINFO_PATH
) -> tuple[str, str, str] | None:
    for entry_id, mount_point, fstype, mount_source in _parse_mountinfo(mountinfo_path):
        if entry_id == mnt_id:
            return mount_point, fstype, mount_source
    return None


def _is_safe_fsname(path: str) -> bool:
    return all(ch not in path for ch in (",", "\\", "\n", "\r", "\0"))


class MountManager:
    """Core logic for authorized Waydroid shared-folder configuration and mounting."""

    def __init__(
        self,
        *,
        config_dir: str = DEFAULT_CONFIG_DIR,
        mountinfo_path: str = MOUNTINFO_PATH,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        authorizer: Callable[[int, str | None, str, str], None] | None = None,
        passwd_lookup: Callable[[int], pwd.struct_passwd] = pwd.getpwuid,
        mnt_id_lookup: Callable[[int], int] | None = None,
    ) -> None:
        self.config_dir = config_dir
        self.mountinfo_path = mountinfo_path
        self.runner = runner
        self.authorizer = authorizer or self._default_authorize
        self.passwd_lookup = passwd_lookup
        self.on_mounts_changed: Callable[[int], None] | None = None
        if mnt_id_lookup is not None:
            self._mnt_id_lookup: Callable[[int], int] | None = mnt_id_lookup
        elif mountinfo_path == MOUNTINFO_PATH:
            self._mnt_id_lookup = _get_fd_mnt_id
        else:
            self._mnt_id_lookup = None

    def _default_authorize(
        self, caller_uid: int, sender: str | None, operation: str, target: str
    ) -> None:
        if caller_uid == 0:
            return
        if not sender:
            raise MountError("Unable to identify D-Bus caller")
        try:
            result = self.runner(
                [
                    "pkcheck",
                    "--action-id",
                    POLKIT_ACTION_ID,
                    "--system-bus-name",
                    sender,
                    "--allow-user-interaction",
                    "--detail",
                    "operation",
                    operation,
                    "--detail",
                    "target",
                    target,
                ],
                capture_output=True,
                text=True,
            )
        except OSError as e:
            raise MountError(f"Authorization helper failed: {e}") from e
        if result.returncode:
            raise MountError("Shared folder authorization was declined")

    def _caller_identity(self, caller_uid: int) -> tuple[int, int, str]:
        try:
            pw = self.passwd_lookup(caller_uid)
        except KeyError as e:
            raise MountError(f"Unknown calling user: {caller_uid}") from e
        return int(pw.pw_uid), int(pw.pw_gid), os.path.realpath(pw.pw_dir)

    def _config_path(self, caller_uid: int) -> str:
        return os.path.join(self.config_dir, f"{int(caller_uid)}.json")

    def _load_entries(self, caller_uid: int) -> list[dict[str, str]]:
        path = self._config_path(caller_uid)
        if not os.path.exists(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise MountError(f"Failed to read shared folder configuration: {e}") from e
        raw_mounts = data.get("mounts", []) if isinstance(data, dict) else []
        entries: list[dict[str, str]] = []
        for item in raw_mounts:
            if (
                isinstance(item, dict)
                and isinstance(item.get("source"), str)
                and isinstance(item.get("target"), str)
            ):
                entries.append({"source": item["source"], "target": item["target"]})
        return entries

    def _save_entries(self, caller_uid: int, entries: list[dict[str, str]]) -> None:
        os.makedirs(self.config_dir, mode=0o700, exist_ok=True)
        try:
            os.chmod(self.config_dir, 0o700)
        except OSError:
            pass
        path = self._config_path(caller_uid)
        payload = json.dumps({"version": 1, "mounts": entries}, indent=2) + "\n"
        fd, tmp_path = tempfile.mkstemp(
            prefix=f".{int(caller_uid)}.", suffix=".tmp", dir=self.config_dir
        )
        try:
            os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        # SetMounts can persist a partial update before reporting an unmount
        # error. Notify observers of every committed configuration change.
        if self.on_mounts_changed is not None:
            self.on_mounts_changed(caller_uid)

    def _canonicalize_absolute(self, raw_path: str, label: str) -> str:
        path = str(raw_path)
        if not path or "\0" in path or not os.path.isabs(path):
            raise MountError(f"{label} must be an absolute path")
        return os.path.realpath(path)

    def _validate_target_path(
        self, target_str: str, caller_uid: int, caller_home: str
    ) -> str:
        if _is_forbidden_path(target_str):
            raise MountError(f"Target directory is not allowed: {target_str}")
        parsed = extract_waydroid_media_parts(target_str)
        if parsed is None:
            raise MountError(
                "Target must be a subdirectory under waydroid/data/media/<android_uid>/"
            )
        prefix_dir, _android_uid, _rel_parts = parsed
        if _is_forbidden_path(prefix_dir):
            raise MountError(f"Target directory is not allowed: {target_str}")
        if caller_uid != 0 and not _is_subpath(prefix_dir, caller_home):
            try:
                prefix_fd, prefix_stat = _open_dir_nofollow(prefix_dir)
            except OSError as e:
                raise MountError(f"Invalid target parent directory: {e}") from e
            os.close(prefix_fd)
            if prefix_stat.st_uid != caller_uid:
                raise MountError(
                    "Target Waydroid data directory must belong to the calling user"
                )
        return target_str

    def _open_and_validate_pair(
        self, source: str, target: str, caller_uid: int, caller_home: str
    ) -> tuple[str, str, int, int, os.stat_result]:
        source_str = self._canonicalize_absolute(source, "Source")
        target_str = self._canonicalize_absolute(target, "Target")

        if _is_forbidden_path(source_str):
            raise MountError(f"Source directory is not allowed: {source_str}")
        self._validate_target_path(target_str, caller_uid, caller_home)

        if (
            source_str == target_str
            or _is_subpath(target_str, source_str)
            or _is_subpath(source_str, target_str)
        ):
            raise MountError("Source and target directories must not overlap")

        source_fd = -1
        target_fd = -1
        try:
            try:
                source_fd, source_stat = _open_dir_nofollow(source_str)
            except OSError as e:
                raise MountError(f"Invalid source directory '{source_str}': {e}") from e

            if caller_uid != 0 and source_stat.st_uid != caller_uid:
                raise MountError("Source directory must be owned by the calling user")

            try:
                target_fd, target_stat = _open_dir_nofollow(target_str)
            except OSError as e:
                raise MountError(f"Invalid target directory '{target_str}': {e}") from e

            if caller_uid != 0 and (
                target_stat.st_uid == 0 or target_stat.st_gid == 0
            ):
                raise MountError("Target directory must not be owned by root")

            return source_str, target_str, source_fd, target_fd, target_stat
        except BaseException:
            if source_fd >= 0:
                os.close(source_fd)
            if target_fd >= 0:
                os.close(target_fd)
            raise

    def _validate_pair(
        self, source: str, target: str, caller_uid: int, caller_home: str
    ) -> tuple[str, str]:
        source_str, target_str, source_fd, target_fd, _ = self._open_and_validate_pair(
            source, target, caller_uid, caller_home
        )
        os.close(source_fd)
        os.close(target_fd)
        return source_str, target_str

    def _get_fuse_major_version(self) -> int:
        try:
            fuse_version_result = self.runner(
                ["bindfs", "--fuse-version"],
                capture_output=True,
                text=True,
            )
        except OSError as e:
            raise MountError(f"Failed to run bindfs: {e}") from e
        if fuse_version_result.returncode != 0:
            raise MountError(
                f"Failed to query bindfs FUSE version: {fuse_version_result.stderr.strip()}"
            )
        lines = fuse_version_result.stdout.splitlines()
        if not lines:
            raise MountError("Unexpected empty output from bindfs --fuse-version")
        tokens = lines[0].split()
        if len(tokens) < 5:
            raise MountError(f"Unexpected bindfs --fuse-version output: {lines[0]}")
        try:
            return int(tokens[4].split(".")[0])
        except ValueError as e:
            raise MountError(f"Invalid bindfs FUSE version: {tokens[4]}") from e

    def _unmount_if_bindfs(self, target_str: str) -> dict[str, object]:
        try:
            parent_fd, target_fd = _open_mount_target_nofollow(target_str)
        except FileNotFoundError as e:
            if _get_top_mount(target_str, self.mountinfo_path) is None:
                return {"returncode": 0, "stdout": "", "stderr": ""}
            raise MountError(
                f"Mount target '{target_str}' disappeared before unmount: {e}"
            ) from e
        except OSError as e:
            raise MountError(
                f"Refusing to unmount invalid target '{target_str}': {e}"
            ) from e

        try:
            if self._mnt_id_lookup is not None:
                parent_mnt_id = self._mnt_id_lookup(parent_fd)
                target_mnt_id = self._mnt_id_lookup(target_fd)
                if target_mnt_id == parent_mnt_id:
                    return {"returncode": 0, "stdout": "", "stderr": ""}
                mount_entry = _get_mount_by_id(target_mnt_id, self.mountinfo_path)
                if mount_entry is None:
                    raise MountError(
                        f"Mount entry {target_mnt_id} for {target_str} not found in mount table"
                    )
                _mount_point, fstype, _mount_source = mount_entry
            else:
                top_mount = _get_top_mount(target_str, self.mountinfo_path)
                if top_mount is None:
                    return {"returncode": 0, "stdout": "", "stderr": ""}
                fstype, _mount_source = top_mount

            if fstype != BINDFS_FSTYPE:
                raise MountError(
                    f"Refusing to unmount non-bindfs filesystem ({fstype}) at {target_str}"
                )
            try:
                result = self.runner(
                    ["umount", "-n", "-c", "-i", "-l", f"/proc/self/fd/{target_fd}"],
                    capture_output=True,
                    text=True,
                    pass_fds=(target_fd,),
                )
            except OSError as e:
                raise MountError(f"OS Error: {e}") from e
            return {
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        finally:
            os.close(parent_fd)
            os.close(target_fd)

    def _require_unmount_if_bindfs(self, target_str: str) -> dict[str, object]:
        result = self._unmount_if_bindfs(target_str)
        if int(result["returncode"]) != 0:
            stderr = str(result.get("stderr") or "").strip()
            detail = stderr or f"umount exited with status {result['returncode']}"
            raise MountError(f"Failed to unmount {target_str}: {detail}")
        return result

    def list_mounts(self, caller_uid: int) -> list[tuple[str, str]]:
        return [
            (entry["source"], entry["target"])
            for entry in self._load_entries(caller_uid)
        ]

    def add_mount(
        self, caller_uid: int, sender: str | None, source: str, target: str
    ) -> dict[str, object]:
        _, _, caller_home = self._caller_identity(caller_uid)
        source_str, target_str = self._validate_pair(
            source, target, caller_uid, caller_home
        )

        entries = self._load_entries(caller_uid)
        for existing in entries:
            if existing["source"] == source_str and existing["target"] == target_str:
                return {
                    "returncode": 0,
                    "stdout": "",
                    "stderr": "",
                    "source": source_str,
                    "target": target_str,
                }
            if existing["target"] == target_str:
                raise MountError(
                    f"Target directory is already configured: {target_str}"
                )

        self.authorizer(
            caller_uid, sender, f"share {source_str} with", target_str
        )

        # Re-validate after interactive polkit wait to guard against concurrent edits.
        source_str, target_str = self._validate_pair(
            source_str, target_str, caller_uid, caller_home
        )
        entries = self._load_entries(caller_uid)
        for existing in entries:
            if existing["source"] == source_str and existing["target"] == target_str:
                return {
                    "returncode": 0,
                    "stdout": "",
                    "stderr": "",
                    "source": source_str,
                    "target": target_str,
                }
            if existing["target"] == target_str:
                raise MountError(
                    f"Target directory is already configured: {target_str}"
                )
        entries.append({"source": source_str, "target": target_str})
        self._save_entries(caller_uid, entries)
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "source": source_str,
            "target": target_str,
        }

    def remove_mount(
        self, caller_uid: int, sender: str | None, source: str, target: str
    ) -> dict[str, object]:
        _, _, caller_home = self._caller_identity(caller_uid)
        raw_source = str(source)
        raw_target = str(target)
        norm_source = (
            os.path.realpath(raw_source) if os.path.isabs(raw_source) else raw_source
        )
        norm_target = (
            os.path.realpath(raw_target) if os.path.isabs(raw_target) else raw_target
        )

        entries = self._load_entries(caller_uid)
        matched = [
            entry
            for entry in entries
            if (entry["source"] in (raw_source, norm_source))
            and (entry["target"] in (raw_target, norm_target))
        ]
        if not matched:
            raise MountError("Shared folder entry not found")

        removed_source = matched[0]["source"]
        removed_target = matched[0]["target"]
        self.authorizer(
            caller_uid,
            sender,
            f"stop sharing {removed_source} with",
            removed_target,
        )

        entries = self._load_entries(caller_uid)
        remaining = [
            entry
            for entry in entries
            if not (
                entry["source"] == removed_source and entry["target"] == removed_target
            )
        ]

        still_used = any(entry["target"] == removed_target for entry in remaining)
        unmount_result: dict[str, object] = {"returncode": 0, "stdout": "", "stderr": ""}
        if not still_used:
            self._validate_target_path(removed_target, caller_uid, caller_home)
            unmount_result = self._require_unmount_if_bindfs(removed_target)

        self._save_entries(caller_uid, remaining)
        return unmount_result

    def set_mounts(
        self,
        caller_uid: int,
        sender: str | None,
        mounts: list[tuple[str, str]],
    ) -> dict[str, object]:
        _, _, caller_home = self._caller_identity(caller_uid)

        def validate_all() -> list[dict[str, str]]:
            validated: list[dict[str, str]] = []
            seen_targets: dict[str, str] = {}
            for raw_source, raw_target in mounts:
                source_str, target_str = self._validate_pair(
                    str(raw_source), str(raw_target), caller_uid, caller_home
                )
                prev = seen_targets.get(target_str)
                if prev is not None:
                    if prev == source_str:
                        continue
                    raise MountError(
                        f"Duplicate target directory in configuration: {target_str}"
                    )
                seen_targets[target_str] = source_str
                validated.append({"source": source_str, "target": target_str})
            return validated

        validated = validate_all()
        self.authorizer(
            caller_uid,
            sender,
            "update Waydroid shared folders for",
            f"{len(validated)} folder(s)",
        )
        validated = validate_all()

        previous = self._load_entries(caller_uid)
        new_by_target = {entry["target"]: entry["source"] for entry in validated}
        failed_targets: set[str] = set()
        errors: list[str] = []
        seen_unmount_targets: set[str] = set()
        for old in previous:
            old_target = old["target"]
            if new_by_target.get(old_target) == old["source"]:
                continue
            if old_target in seen_unmount_targets:
                continue
            seen_unmount_targets.add(old_target)
            try:
                self._validate_target_path(old_target, caller_uid, caller_home)
                self._require_unmount_if_bindfs(old_target)
            except MountError as e:
                failed_targets.add(old_target)
                errors.append(str(e))

        if failed_targets:
            # Keep failed old entries authorized for retry and preserve unchanged
            # entries, while dropping entries whose mounts were already torn down.
            remaining_previous = [
                old
                for old in previous
                if old["target"] in failed_targets
                or new_by_target.get(old["target"]) == old["source"]
            ]
            if remaining_previous != previous:
                self._save_entries(caller_uid, remaining_previous)
            raise MountError("; ".join(errors))

        self._save_entries(caller_uid, validated)
        return {"returncode": 0, "stdout": "", "stderr": ""}

    def bind_mount(
        self,
        caller_uid: int,
        source: str,
        target: str,
        uid: int,
        gid: int,
    ) -> dict[str, object]:
        eff_uid, eff_gid, caller_home = self._caller_identity(caller_uid)
        req_uid = int(uid)
        req_gid = int(gid)
        if caller_uid != 0 and (req_uid != eff_uid or req_gid != eff_gid):
            raise MountError("Shared folder ownership must match the calling user")
        create_uid = req_uid if caller_uid == 0 else eff_uid
        create_gid = req_gid if caller_uid == 0 else eff_gid

        source_str = self._canonicalize_absolute(source, "Source")
        target_str = self._canonicalize_absolute(target, "Target")

        if caller_uid != 0:
            entries = self._load_entries(caller_uid)
            authorized = any(
                entry["source"] == source_str and entry["target"] == target_str
                for entry in entries
            )
            if not authorized:
                raise MountError(
                    "Shared folder is not authorized; add it in Waydroid Helper first"
                )

        # Validate target path before inspecting/cleaning existing mounts.
        self._validate_target_path(target_str, caller_uid, caller_home)
        top_mount = _get_top_mount(target_str, self.mountinfo_path)
        if top_mount is not None:
            fstype, mount_source = top_mount
            if fstype != BINDFS_FSTYPE:
                raise MountError(
                    f"Refusing to mount over existing non-bindfs mount ({fstype}) at {target_str}"
                )
            if mount_source == source_str:
                try:
                    os.stat(target_str)
                except OSError as error:
                    if error.errno != errno.ENOTCONN:
                        raise MountError(f"Could not check existing shared folder: {error}") from error
                else:
                    return {"returncode": 0, "stdout": "", "stderr": ""}
            unmount_res = self._unmount_if_bindfs(target_str)
            if unmount_res["returncode"] != 0:
                return unmount_res

        source_fd = -1
        target_fd = -1
        try:
            (
                source_str,
                target_str,
                source_fd,
                target_fd,
                target_stat,
            ) = self._open_and_validate_pair(
                source_str, target_str, caller_uid, caller_home
            )

            fuse_major = self._get_fuse_major_version()
            mount_opts = ["nodev", "nosuid"]
            if fuse_major < 3:
                mount_opts.append("nonempty")
            if _is_safe_fsname(source_str):
                mount_opts.append(f"fsname={source_str}")

            command = [
                "bindfs",
                "-o",
                ",".join(mount_opts),
                "-u",
                str(target_stat.st_uid),
                "-g",
                str(target_stat.st_gid),
                f"--create-for-user={create_uid}",
                f"--create-for-group={create_gid}",
                f"/proc/self/fd/{source_fd}",
                f"/proc/self/fd/{target_fd}",
            ]

            result = self.runner(
                command,
                capture_output=True,
                text=True,
                pass_fds=(source_fd, target_fd),
            )
            if result.returncode == 0:
                try:
                    resolved_target = os.readlink(f"/proc/self/fd/{target_fd}")
                except OSError:
                    resolved_target = target_str
                if resolved_target != target_str:
                    # Target was moved concurrently during mount; undo the displaced mount.
                    try:
                        self._unmount_if_bindfs(resolved_target)
                    except MountError:
                        pass
                    raise MountError("Target directory changed concurrently during mount")

            return {
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        except MountError:
            raise
        except OSError as e:
            raise MountError(f"OS Error: {e}") from e
        except Exception as e:
            raise MountError(f"Unexpected error: {e}") from e
        finally:
            if source_fd >= 0:
                os.close(source_fd)
            if target_fd >= 0:
                os.close(target_fd)

    def unmount(self, caller_uid: int, target: str) -> dict[str, object]:
        _, _, caller_home = self._caller_identity(caller_uid)
        target_str = self._canonicalize_absolute(target, "Target")
        self._validate_target_path(target_str, caller_uid, caller_home)

        if caller_uid != 0:
            entries = self._load_entries(caller_uid)
            if not any(entry["target"] == target_str for entry in entries):
                raise MountError(
                    "Shared folder target is not in the caller's authorized list"
                )

        return self._unmount_if_bindfs(target_str)


# One request per line. Android commands must not consume the next request.
_USER_QUERY = """
while read -r request; do
    user=
    if [ "$(getprop sys.boot_completed)" = 1 ]; then
        user=$(cmd activity get-current-user </dev/null 2>/dev/null) || user=
    fi
    echo "$user"
done
"""


class MountService(dbus.service.Object):
    def __init__(self, manager: MountManager | None = None):
        self.bus = dbus.SystemBus()
        self.manager = manager or MountManager()
        self.manager.on_mounts_changed = self.MountsChanged
        self._user_query: subprocess.Popen[bytes] | None = None
        self._idle_source = 0
        bus_name = dbus.service.BusName("id.waydro.Mount", bus=self.bus)
        dbus.service.Object.__init__(self, bus_name, "/org/waydro/Mount")

    def _caller_uid(self, sender: str | None) -> int:
        if not sender:
            raise MountError("Unable to identify D-Bus caller")
        return int(self.bus.get_unix_user(sender))

    @dbus.service.signal("id.waydro.Mount", signature="u")
    def MountsChanged(self, uid):
        pass

    @dbus.service.method(
        "id.waydro.Mount",
        in_signature="",
        out_signature="a(ss)",
        sender_keyword="sender",
    )
    def ListMounts(self, sender=None):
        caller_uid = self._caller_uid(sender)
        return self.manager.list_mounts(caller_uid)

    @dbus.service.method(
        "id.waydro.Mount",
        in_signature="ss",
        out_signature="a{sv}",
        sender_keyword="sender",
    )
    def AddMount(self, source, target, sender=None):
        caller_uid = self._caller_uid(sender)
        return self.manager.add_mount(caller_uid, sender, str(source), str(target))

    @dbus.service.method(
        "id.waydro.Mount",
        in_signature="ss",
        out_signature="a{sv}",
        sender_keyword="sender",
    )
    def RemoveMount(self, source, target, sender=None):
        caller_uid = self._caller_uid(sender)
        return self.manager.remove_mount(caller_uid, sender, str(source), str(target))

    @dbus.service.method(
        "id.waydro.Mount",
        in_signature="a(ss)",
        out_signature="a{sv}",
        sender_keyword="sender",
    )
    def SetMounts(self, mounts, sender=None):
        caller_uid = self._caller_uid(sender)
        pairs = [(str(source), str(target)) for source, target in mounts]
        return self.manager.set_mounts(caller_uid, sender, pairs)

    @dbus.service.method(
        "id.waydro.Mount",
        in_signature="ssuu",
        out_signature="a{sv}",
        sender_keyword="sender",
    )
    def BindMount(self, source, target, uid, gid, sender=None):
        caller_uid = self._caller_uid(sender)
        return self.manager.bind_mount(
            caller_uid, str(source), str(target), int(uid), int(gid)
        )

    @dbus.service.method(
        "id.waydro.Mount",
        in_signature="s",
        out_signature="a{sv}",
        sender_keyword="sender",
    )
    def Unmount(self, target, sender=None):
        caller_uid = self._caller_uid(sender)
        return self.manager.unmount(caller_uid, str(target))

    @dbus.service.method("id.waydro.Mount", in_signature="", out_signature="s")
    def GetVersion(self):
        env_version = os.environ.get("WAYDROID_HELPER_VERSION", "").strip()
        if env_version and not env_version.startswith("@"):
            return env_version
        try:
            from waydroid_helper.build_features import VERSION

            version = str(VERSION).strip()
            if version and not version.startswith("@"):
                return version
        except Exception:
            pass
        return ""

    def _close_user_query(self) -> bool:
        self._idle_source = 0
        proc, self._user_query = self._user_query, None
        if proc is not None:
            proc.stdin.close()
            proc.stdout.close()
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                # Terminate the waiting lxc-attach along with the Waydroid CLI.
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        return GLib.SOURCE_REMOVE

    @dbus.service.method("id.waydro.Mount", in_signature="", out_signature="s")
    def GetCurrentUser(self):
        if self._idle_source:
            GLib.source_remove(self._idle_source)
            self._idle_source = 0
        try:
            # Starting a shell in a frozen container would thaw it until shell exit.
            container = self.bus.get_object(
                "id.waydro.Container", "/ContainerManager", introspect=False
            )
            session = container.GetSession(
                dbus_interface="id.waydro.ContainerManager", timeout=2
            )
            if session.get("state") != "RUNNING":
                self._close_user_query()
                return ""

            proc = self._user_query
            if proc is None or proc.poll() is not None:
                self._close_user_query()
                proc = subprocess.Popen(
                    ["waydroid", "shell", "--", "sh", "-c", _USER_QUERY],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    bufsize=0,
                    start_new_session=True,
                )
                self._user_query = proc

            proc.stdin.write(b"\n")
            if select.select([proc.stdout], [], [], 2)[0]:
                reply = proc.stdout.readline()
                if reply:
                    self._idle_source = GLib.timeout_add_seconds(6, self._close_user_query)
                    value = reply.strip()
                    return value.decode("ascii") if value.isdigit() else ""
        except (OSError, dbus.DBusException):
            pass
        self._close_user_query()
        return ""


def start():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    loop = GLib.MainLoop()
    MountService()
    loop.run()
