"""Control the optional XtMapper service on the emulator's own device."""

import asyncio
import json
import time
from contextlib import suppress
from gettext import gettext as _

from waydroid_helper.util.adb_helper import device_command, open_device_process
from waydroid_helper.util.log import logger
from waydroid_helper.util.subprocess_manager import launch_helper

PREFERENCE = "emulator-key-mapper"
PACKAGE = "xtr.keymapper.debug"
APK = "/system/app/XtMapper/XtMapper.apk"
SERVICE = "wdh_xtmapper"
CONTROL = "debug.wdh.xtmapper"

# init creates the socket before the VM is ready to accept connections.
# Keep the JSON on stdin, outside the shell command and its argument limit.
PROFILE_COMMAND = """
test -f /system/framework/wdh-xtprofiles.dex || exit 42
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
"""


class MissingImporter(RuntimeError):
    pass


def _encode(request):
    data = (json.dumps(request, ensure_ascii=False) + "\n").encode()
    if len(data) >= 1024 * 1024:
        raise ValueError(_("This profile is too large. Shorten the recorded gestures."))
    return data


async def profile_request(serial, data):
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
        raise MissingImporter(
            _("Update the XtMapper extension and restart Waydroid to edit controls.")
        )
    if proc.returncode or not reply:
        logger.warning("XtMapper importer on %s: %s", serial, errors.decode(errors="replace"))
        raise RuntimeError(_("Could not contact the XtMapper profile service. Restart Waydroid."))
    response = await asyncio.to_thread(json.loads, reply)
    if response.get("error") == "changed":
        raise RuntimeError(
            _("The XtMapper profile changed. Cancel and reopen the editor before saving.")
        )
    if response.get("error"):
        raise RuntimeError(_("XtMapper could not read or validate this profile."))
    return response


def _load_profile(package, data, resolution):
    from .xtmapper_profile import Profile

    profile = Profile.load(package, data, resolution)
    labels = {int(k): v.removeprefix("KEY_") for k, v in data["labels"].items()}
    bound = data["bound"] == data["source"] == "WDH " + package
    copy_profile = bool(data["source"] and not bound)
    return profile, labels, copy_profile, data["source"]


class XtMapper:
    def __init__(self, window):
        self.window = window
        self.serial = None
        self.active = False
        self.operation = None
        self.editor = None
        self._prefetch = None
        self._reading = None
        self._read_package = None
        self._saving = False
        self.error = ""

    def attach(self, serial):
        self.serial = serial
        if self.window.preferences.get_string(PREFERENCE) == "xtmapper":
            self.select(True, restore=True)
        else:
            self.window.ime_setup.attach(serial)
            self.window.sync_mapper_settings()

    async def detach(self):
        # The disabled init service belongs to this Android boot. Never
        # issue a command against a replacement session during teardown.
        if self._saving and self.operation and (self.window._is_closing or self.window.restarting):
            await asyncio.gather(self.operation, return_exceptions=True)
        self.serial = None
        reading = self._reading
        self._invalidate()
        if reading:
            await asyncio.gather(reading, return_exceptions=True)
        if self.operation:
            self.operation.cancel()
            await asyncio.gather(self.operation, return_exceptions=True)
            self.operation = None
        self._close_editor()
        self.active = False
        self.error = ""
        self.window.sync_mapper_settings()

    def select(self, enabled, *, restore=False):
        window = self.window
        if (
            self.operation
            or self.editor
            or window._is_closing
            or window.restarting
            or window.profiles.edit
        ):
            return
        if not self.serial:
            window.show_notification(_("Android input is not connected."))
            return
        self.error = ""
        self._invalidate()
        self.operation = asyncio.create_task(self._select(enabled, restore))
        if restore:
            # Keep scrcpy from acquiring input while the stored choice is checked.
            self._route(True)
        window.sync_mapper_settings()

    def open(self):
        self.select(True)

    def _invalidate(self):
        if self._prefetch:
            self._prefetch.cancel()
            self._prefetch = None
        if self._reading:
            self._reading.cancel()
            self._reading = None
        self._read_package = None

    @staticmethod
    def _mappable(package):
        return package not in ("home", PACKAGE, "android", "com.android.systemui")

    def foreground_changed(self):
        # Keep just the current app's snapshot. It is revision-checked by
        # Android on commit. Debounce the intermediate tasks of app launches.
        self._invalidate()
        package = self.window.foreground_package
        if (
            self.active
            and self.serial
            and not self.operation
            and not self.editor
            and self._mappable(package)
        ):
            self._prefetch = asyncio.get_running_loop().call_later(0.45, self._read, package)

    def _read(self, package):
        if self._read_package != package:
            self._invalidate()
            self._read_package = package

            async def load():
                data = _encode(dict(action="get", package=package))
                reply = await profile_request(self.serial, data)
                size = self.window.screen_geometry.get_resolution()
                return await asyncio.to_thread(_load_profile, package, reply, size)

            self._reading = asyncio.create_task(load())
            # A speculative read may never have a consumer. Awaiting this
            # task from F1 will still raise any import error to the user.
            self._reading.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        return self._reading

    def edit(self):
        window = self.window
        if (
            self.operation
            or self.editor
            or not self.active
            or not self.serial
            or window._is_closing
        ):
            return
        package = window.foreground_package
        if not self._mappable(package):
            window.show_notification(_("Open the Android app you want to map first."))
            return
        self.operation = asyncio.create_task(self._edit(package))
        window.sync_mapper_settings()

    async def _edit(self, package):
        window = self.window
        try:
            from .xtmapper_editor import XtMapperEditor

            profile, labels, copy_profile, source = await self._read(package)
            if window.foreground_package != package:
                raise RuntimeError(_("The foreground app changed. Open the editor again."))
            editor = XtMapperEditor(self, profile.snapshot(), labels, copy_profile=copy_profile)
            self._show_editor(editor)
            if copy_profile:
                editor.sync(
                    _("Editing a copy of “%s”. Saving will bind the copy to this app.") % source
                )
        except Exception as error:
            logger.exception("Opening XtMapper controls on %s", self.serial)
            self._invalidate()
            self._close_editor()
            if isinstance(error, MissingImporter):
                await launch_helper("--open-extension", "xtmapper")
            window.show_notification(str(error) or _("Android did not respond."))
        finally:
            self.operation = None
            window.sync_mapper_settings()

    def _show_editor(self, editor):
        self.editor = editor
        toolbar = self.window.toolbar
        toolbar.chrome.add_named(editor.bar, "xtmapper")
        editor.compact(toolbar.tabs.compact)
        self.window.viewport.set_editor(editor.widget)
        editor.canvas.grab_focus()

    def _close_editor(self, *, keep=False):
        if self.editor:
            editor, self.editor = self.editor, None
            editor.suspend()
            self.window.viewport.set_editor(None)
            self.window.toolbar.chrome.remove(editor.bar)
            self.window.sync_mapper_settings()
            if not keep:
                editor.dispose()

    def cancel_edit(self):
        if not self.operation:
            self._close_editor()
            if self._read_package != self.window.foreground_package:
                self.foreground_changed()

    def save_edit(self):
        editor = self.editor
        if not editor or self.operation or editor.drag:
            return
        if editor.original == editor.profile:
            self.cancel_edit()
            return
        if not editor.check_bindings():
            return
        self._invalidate()
        self._saving = True
        size = self.window.screen_geometry.get_resolution()
        self.operation = asyncio.create_task(self._save(editor, size))
        # Remove the GTK target immediately. Do not keep the toolbar, guest
        # input or rendering suspended while the Android service restarts.
        self._close_editor(keep=True)

    async def _resume(self, task):
        await self._start()
        # Restoring the game before the shell Binder handoff finishes can
        # pause MainActivity before it starts the native app observer.
        for _attempt in range(32):
            services = await self._shell("dumpsys", "activity", "services", PACKAGE)
            if "xtr.keymapper.TouchPointer" in services:
                break
            await asyncio.sleep(0.12)
        if task and self.window.android_tasks and self.window.foreground_package == PACKAGE:
            self.window.android_tasks.command("focus", task)
        return "xtr.keymapper.TouchPointer" in services

    async def _save(self, editor, size):
        window = self.window
        profile = editor.profile
        result = None
        started = time.monotonic()
        try:
            data = await asyncio.to_thread(lambda: _encode(profile.export(*size)))
            window.show_notification(_("Saving and activating the XtMapper profile…"))
            # Only the app caches SharedPreferences. Once the app is stopped
            # the storage import and the old Wayland launcher's shutdown are
            # independent. Finish both before starting the new process.
            await self._begin_stop()
            try:
                result, stopped = await asyncio.gather(
                    profile_request(self.serial, data),
                    self._wait_stopped(),
                    return_exceptions=True,
                )
                if isinstance(stopped, Exception):
                    raise stopped
                if isinstance(result, Exception):
                    raise result
            finally:
                running = False
                if self.serial and not window._is_closing and not window.restarting:
                    running = await self._resume(window.foreground_task)
            if running and result["auto"]:
                window.show_notification(_("XtMapper controls saved for %s.") % profile.package)
            else:
                window.show_notification(_("Saved. Activate “%s” in XtMapper.") % result["name"])
        except Exception as error:
            logger.warning("Saving XtMapper controls on %s: %s", self.serial, error)
            if isinstance(result, dict):
                window.show_notification(_("Profile saved. Reopen XtMapper to start mapping."))
            elif self.serial and not window._is_closing and not window.restarting:
                self._show_editor(editor)
                editor.sync(str(error) or _("Android did not respond."))
        finally:
            if self.editor is not editor:
                editor.dispose()
            self._saving = False
            self.operation = None
            window.sync_mapper_settings()
            self.foreground_changed()
            logger.debug("XtMapper save completed in %.2fs", time.monotonic() - started)

    async def _shell(self, *args):
        result = await device_command(self.serial, "shell", *args, timeout=5)
        return result.decode(errors="replace").strip()

    async def _state(self):
        return await self._shell("getprop", "init.svc." + SERVICE)

    async def _app_running(self):
        # pidof returns 1 when Android has not launched the activity yet.
        return bool(await self._shell(f"pidof {PACKAGE} || true"))

    async def _close_app(self):
        await self._shell("am", "force-stop", "--user", "current", PACKAGE)

    async def _start(self):
        # XtMapper accepts its Binder in MainActivity.onCreate. An old activity
        # can otherwise be brought to the front without receiving the new one.
        if await self._app_running():
            await self._close_app()
        await self._shell("setprop", CONTROL, "start")
        for attempt in range(30):
            await asyncio.sleep(0.2)
            # init reports running before the launcher opens the Wayland
            # socket. The shell service launches the app after connecting.
            state = await self._state()
            if state == "running" and await self._app_running():
                return
            if attempt >= 4 and state in ("", "stopped"):
                break
        raise RuntimeError(
            _("XtMapper did not start. Restart Waydroid after installing the extension.")
        )

    async def _finish_stop(self):
        # Waydroid can mount cgroups read-only. init then reports "stopping"
        # without signalling the process. Only signal the verified shell
        # server belonging to this init service, never a generic app_process.
        pid = await self._shell("getprop", "init.svc_debug_pid." + SERVICE)
        if not pid.isascii() or not pid.isdecimal() or int(pid) <= 1:
            return
        args = (await self._shell("cat", f"/proc/{pid}/cmdline")).split("\0")
        if (
            f"-Djava.class.path={APK}" in args
            and "xtr.keymapper.server.RemoteServiceShell" in args
            and any(arg.startswith("--native-wayland-fd=") for arg in args)
        ):
            await self._shell("kill", "-TERM", pid)

    async def _stop(self):
        await self._begin_stop()
        await self._wait_stopped()

    async def _begin_stop(self):
        # Closing the client first lets XtMapper release active touches
        # through its Binder death callback and remove the Android overlay.
        await self._close_app()
        if await self._state() != "stopped":
            await self._shell("setprop", CONTROL, "stop")

    async def _wait_stopped(self):
        signalled = False
        for attempt in range(20):
            state = await self._state()
            if state == "stopped":
                return
            if state == "stopping" and attempt >= 2 and not signalled:
                signalled = True
                try:
                    await self._finish_stop()
                except RuntimeError as error:
                    # The process may have exited between getprop and kill.
                    logger.debug("XtMapper stop on %s: %s", self.serial, error)
            await asyncio.sleep(0.15)
        raise RuntimeError(_("XtMapper is still running. Helper mappings remain off."))

    def _route(self, active):
        if self.active != active:
            self.active = active
            self.window.mapper_changed()

    async def _enable(self, restore):
        window = self.window
        if restore:
            if not await window.extension_repository.is_installed("xtmapper"):
                window.preferences.reset(PREFERENCE)
                raise RuntimeError(_("The XtMapper extension is missing. Using Waydroid Helper."))
        elif not await window.require_extension("xtmapper"):
            return False
        path = await self._shell(f"pm path --user current {PACKAGE} || true")
        if not path:
            raise RuntimeError(_("Restart Waydroid to load the XtMapper extension."))
        if "package:" + APK not in path.splitlines():
            raise RuntimeError(_("Another installation of XtMapper is overriding the extension."))

        # Release Helper's bindings and pointer lock before the new client
        # can map its input surface. Keep navigation and the task bar alive.
        self._route(True)
        await window.ime_setup.detach()
        state = await self._state()
        if state == "running" and await self._app_running():
            await self._shell(
                "am",
                "start",
                "--user",
                "current",
                "-n",
                PACKAGE + "/xtr.keymapper.activity.MainActivity",
            )
        else:
            if state and state != "stopped":
                await self._stop()
            await self._start()
        return True

    async def _select(self, enabled, restore):
        window = self.window
        dialog = window.device_settings
        try:
            if enabled:
                if not await self._enable(restore):
                    return
            else:
                if self.active:
                    await self._stop()
                self._route(False)
            if not window.preferences.set_string(PREFERENCE, "xtmapper" if enabled else "helper"):
                raise RuntimeError(_("Could not save the key mapper setting."))
            if (
                enabled
                and not restore
                and dialog
                and dialog is window.device_settings
                and dialog.stack.get_visible_child_name() == "input"
            ):
                dialog.force_close()
        except Exception as error:
            logger.warning("XtMapper on %s: %s", self.serial, error)
            # A lost ADB connection is not confirmation that the service
            # stopped. Keep native input exclusive until its state is known.
            if enabled and self.active:
                try:
                    if await self._state() in ("", "stopped"):
                        self._route(False)
                except Exception:
                    logger.warning("Could not check XtMapper status on %s", self.serial)
            self.error = str(error) or _("Android did not respond.")
            window.show_notification(self.error)
        finally:
            self.operation = None
            if not self.active and not window.ime_setup.serial and self.serial:
                window.ime_setup.attach(self.serial)
            window.sync_mapper_settings()
            self.foreground_changed()
