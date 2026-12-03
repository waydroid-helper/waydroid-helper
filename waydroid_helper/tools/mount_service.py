import os
import pwd
import subprocess
from typing import final

import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

import dbus


@final
class MountError(dbus.DBusException):
    _dbus_error_name = "id.waydro.MountError"


class MountService(dbus.service.Object):
    def __init__(self):
        self.bus = dbus.SystemBus()
        bus_name = dbus.service.BusName("id.waydro.Mount", bus=self.bus)
        dbus.service.Object.__init__(self, bus_name, "/org/waydro/Mount")

    def _authorize(self, sender, operation, target):
        # Authorize the live D-Bus connection, not a caller-provided PID or
        # uid. A unique bus name cannot be reused after a client disconnects.
        # Include the concrete operation and destination in the agent prompt.
        caller = self.bus.get_unix_user(sender)
        if caller != 0:
            result = subprocess.run(
                ["pkcheck", "--action-id", "com.jaoushingan.WaydroidHelper.mount",
                 "--system-bus-name", sender, "--allow-user-interaction",
                 "--detail", "operation", operation, "--detail", "target", target],
                capture_output=True, text=True,
            )
            if result.returncode:
                raise MountError("Shared folder authorization was declined")
        return caller

    @dbus.service.method("id.waydro.Mount", in_signature="ssuu", out_signature="a{sv}", sender_keyword="sender")
    def BindMount(self, source, target, uid, gid, sender=None):
        source_str = os.path.realpath(str(source))
        target_str = os.path.realpath(str(target))
        caller = self._authorize(sender, f"mount {source_str} on", target_str)
        if caller and (int(uid) != caller or int(gid) != pwd.getpwuid(caller).pw_gid):
            raise MountError("Shared folder ownership must match the calling user")
        try:
            stat_info = os.stat(target_str)
            fuse_version_result = subprocess.run(
                ["bindfs", "--fuse-version"],
                capture_output=True,
                text=True,
            )
            fuse_version = fuse_version_result.stdout.splitlines()[0].split()[4]

            src_uid_i = int(uid)
            src_gid_i = int(gid)

            command = [
                "bindfs",
                "-u",
                str(stat_info.st_uid),
                "-g",
                str(stat_info.st_gid),
                f"--create-for-user={src_uid_i}",
                f"--create-for-group={src_gid_i}",
                source_str,
                target_str,
            ]
            if int(fuse_version.split('.')[0]) < 3:
                command[1:1] = [
                    "-o",
                    "nonempty",
                ]

            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
            )
            return {
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        except OSError as e:
            error_msg = f"OS Error: {str(e)}"
            raise MountError(error_msg)
        except Exception as e:
            error_msg = f"Unexpected error: {str(e)}"
            raise MountError(error_msg)

    @dbus.service.method("id.waydro.Mount", in_signature="s", out_signature="a{sv}", sender_keyword="sender")
    def Unmount(self, target, sender=None):
        target_str = os.path.realpath(str(target))
        self._authorize(sender, "unmount", target_str)
        try:
            result = subprocess.run(
                ["umount", "-l", target_str], capture_output=True, text=True
            )
            return {
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        except OSError as e:
            error_msg = f"OS Error: {str(e)}"
            raise MountError(error_msg)
        except Exception as e:
            error_msg = f"Unexpected error: {str(e)}"
            raise MountError(error_msg)

    @dbus.service.method("id.waydro.Mount", in_signature="", out_signature="s")
    def GetCurrentUser(self):
        try:
            boot_check = subprocess.run(
                ["waydroid", "shell", "--", "sh", "-c", "getprop sys.boot_completed"],
                capture_output=True,
                text=True,
                timeout=5
            )
            boot_completed = boot_check.stdout.strip()
            if boot_completed != "1":
                return ""
            result = subprocess.run(
                ["waydroid", "shell", "--", "sh", "-c", "am get-current-user"],
                capture_output=True,
                text=True,
                timeout=5
            )
            output = result.stdout.strip()
            if "Can't find service: activity" in output:
                return ""
            return output
        except Exception as e:
            return ""


def start():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    loop = GLib.MainLoop()
    MountService()
    loop.run()
