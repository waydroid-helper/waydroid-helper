# pyright: reportUnknownVariableType=false,reportMissingImports=false

from gi.repository import Adw, Gio, GLib, GObject, Gtk
from gi.events import GLibEventLoopPolicy
import sys
import os
import asyncio
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")


from waydroid_helper.util.host import APP_ID

Adw.init()

class WaydroidHelperApplication(Adw.Application):
    """The main application singleton class."""

    def __init__(self, version: str):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.version = version

        self.logger = None

        self.add_main_option(
            "log-level",
            ord("l"),  # Using 'l' as a short name
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            "Set the logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)",
            "LEVEL",
        )

        self.add_main_option("open-extension", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             "Open an extension detail page", "ID")

        self.create_action(
            "quit",
            # pyright: ignore[reportUnknownArgumentType]
            lambda *_: self.quit(),
            ["<primary>q"],
        )
        self.create_action("about", self.on_about_action)
        self.create_action("preferences", self.on_preferences_action)

    def do_command_line(self, command_line):
        self.activate()
        extension = command_line.get_options_dict().lookup_value("open-extension", None)
        if extension is not None and os.getuid() != 0:
            from .ui.window import WaydroidHelperWindow
            win = next(win for win in self.get_windows() if isinstance(win, WaydroidHelperWindow))
            win.present()
            win.open_extension(extension.get_string())
        return 0

    def do_activate(self):
        """Called when the application is activated.

        We raise the application's main window, creating it if
        necessary.
        """

        uid = os.getuid()
        if uid == 0:
            from waydroid_helper.compat_widget import MessageDialog
            win = Adw.ApplicationWindow(application=self)
            def dialog_response(
                dialog: MessageDialog, response: Gtk.ResponseType | str
            ):
                win.close()

            dialog = MessageDialog(
                parent=win, heading="Error", body="Cannot run as root user!"
            )
            dialog.add_response(Gtk.ResponseType.OK, "OK")
            dialog.connect(  # pyright: ignore[reportUnknownMemberType]
                "response", dialog_response
            )
            win.present()
            dialog.present()

        else:
            win = self.props.active_window
            if not win: 
                from waydroid_helper.util.log import logger
                from .ui.window import WaydroidHelperWindow

                self.logger = logger
                win = WaydroidHelperWindow(application=self)
            win.present()

    def on_about_action(self, widget: Gtk.Widget, _: GObject.Object):
        """Callback for the app.about action."""
        about = Adw.AboutWindow(
            transient_for=self.props.active_window,
            application_name="waydroid-helper",
            application_icon=APP_ID,
            developer_name="rikka",
            version=self.version,
            developers=["rikka"],
            copyright="© 2024 rikka",
        )
        about.present()

    def on_preferences_action(self, widget: Gtk.Widget, _: GObject.Object):
        """Callback for the app.preferences action."""
        from .ui.window import WaydroidHelperWindow

        window = self.get_active_window()
        if isinstance(window, WaydroidHelperWindow):
            window.show_preferences()

    def create_action(
        self,
        name: str,
        callback: Callable[[Gtk.Widget, GObject.Object], None],
        shortcuts: list[str] | None = None,
    ):
        """Add an application action.

        Args:
            name: the name of the action
            callback: the function to be called when the action is
              activated
            shortcuts: an optional list of accelerators
        """
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)
        if shortcuts:
            self.set_accels_for_action(f"app.{name}", shortcuts)

    def do_shutdown(self):
        """应用程序关闭时的清理工作"""
        sys.stderr.write("Application is shutting down...\n")

        try:
            # 清理所有multiprocessing子进程（主要是KeyMapper等）
            self._cleanup_child_processes()

            # 清理日志系统
            self._cleanup_logging_system()

            sys.stderr.write("Cleanup resources completed\n")
        except Exception as e:
            sys.stderr.write(f"Cleanup resources failed: {e}\n")

        # 调用父类的shutdown方法
        Adw.Application.do_shutdown(self)

    def _cleanup_logging_system(self):
        """清理日志系统资源"""
        try:
            from waydroid_helper.util import log
            log.cleanup_logging()
        except Exception as e:
            sys.stderr.write(f"Cleanup logging system failed: {e}\n")

    def _cleanup_child_processes(self):
        """清理所有子进程"""
        import multiprocessing

        try:
            # 获取当前所有活跃的子进程
            active_children = multiprocessing.active_children()
            if active_children:
                sys.stderr.write(
                    f"Found {len(active_children)} active child processes, cleaning up...\n")

                for child in active_children:
                    try:
                        if child.is_alive():
                            sys.stderr.write(
                                f"Terminate process: {child.name} (PID: {child.pid})\n")
                            child.terminate()
                    except Exception as e:
                        sys.stderr.write(
                            f"Terminate process {child.name} failed: {e}\n")

                # 给进程一点时间正常退出
                import time
                time.sleep(0.1)

                # 强制杀死仍然存活的进程
                for child in active_children:
                    try:
                        if child.is_alive():
                            sys.stderr.write(
                                f"Force kill process: {child.name} (PID: {child.pid})\n")
                            child.kill()
                    except Exception:
                        pass

        except Exception as e:
            sys.stderr.write(f"Cleanup child processes failed: {e}\n")


def main(version: str):
    """The application's entry point."""
    asyncio.set_event_loop_policy(
        GLibEventLoopPolicy()  # pyright:ignore[reportUnknownArgumentType]
    )

    import multiprocessing
    multiprocessing.set_start_method("spawn", force=True)

    app = WaydroidHelperApplication(version)
    return app.run(sys.argv)
