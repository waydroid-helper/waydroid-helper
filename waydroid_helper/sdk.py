# pyright: reportAny=false
# pyright: reportAttributeAccessIssue=false,reportUnknownArgumentType=false,reportUnknownMemberType=false

"""
Clean SDK Layer for Waydroid Helper

This module implements a clean SDK that handles Waydroid operations without
managing state or emitting events. It's a pure interface to Waydroid functionality.
"""

import asyncio
import configparser
import os
import re
import shlex
from dataclasses import dataclass

from gi.repository import GLib
from gi.repository.GObject import ParamSpec

from waydroid_helper.util.host import host_app_file, host_command
from waydroid_helper.util import SubprocessError, SubprocessJob, SubprocessManager, logger
from waydroid_helper.models import SessionState


@dataclass(frozen=True)
class SessionInfo:
    """One status snapshot shared by the desktop and embedded launchers."""

    state: SessionState
    wayland_display: str | None = None
    ip_address: str | None = None

    @classmethod
    def from_output(cls, output: str) -> "SessionInfo":
        # Waydroid releases have used both WayDroid and Waydroid in this
        # message. It also exits successfully when uninitialized, so the
        # diagnostic must be classified before parsing the status fields.
        if "waydroid is not initialized" in output.casefold():
            return cls(SessionState.UNINITIALIZED)
        fields = {}
        for line in output.splitlines():
            name, separator, value = line.partition(":")
            if separator:
                fields[name.strip().casefold()] = value.strip()
        state = {
            "RUNNING": SessionState.RUNNING,
            "STOPPED": SessionState.STOPPED,
        }.get(fields.get("session", "").upper(), SessionState.LOADING)
        if state == SessionState.LOADING:
            logger.warning("Unrecognized Waydroid status output: %r", output)
        ip = fields.get("ip address")
        return cls(
            state,
            fields.get("wayland display") or None,
            None if not ip or ip == "UNKNOWN" else ip,
        )


class WaydroidSDK:
    """
    Pure Waydroid SDK that handles session management.
    
    This SDK:
    - Provides clean interfaces to Waydroid operations
    - Returns results without managing state
    - Has no knowledge of models or UI
    """
    
    def __init__(self):
        self._subprocess = SubprocessManager()

    async def get_session_info(self) -> SessionInfo:
        """Read a locale-independent snapshot, propagating command failures."""
        result = await self._subprocess.submit(
            "waydroid status", env={"LC_ALL": "C"}, timeout=20, shell=False
        ).get()
        return SessionInfo.from_output(result["stdout"])
    
    async def get_session_status(self) -> SessionState:
        """Get current Waydroid session status"""
        try:
            return (await self.get_session_info()).state
                
        except SubprocessError as e:
            logger.error(f"Failed to get Waydroid status: {e}")
            return SessionState.UNINITIALIZED
    
    async def start_session(self, wait: bool = False) -> bool:
        """Start Waydroid session"""
        try:
            if wait:
                await self._subprocess.submit("waydroid session start", flag=True, shell=False).get()
            else:
                await self._subprocess.start("waydroid session start", flag=True, shell=False)
            return True
        except SubprocessError as e:
            logger.error(f"Failed to start Waydroid session: {e}")
            return False
    
    async def stop_session(self, wait: bool = False) -> bool:
        """Stop Waydroid session"""
        try:
            if wait:
                await self._subprocess.submit(
                    "waydroid session stop", flag=True, shell=False,
                    env={"LC_ALL": "C"}, timeout=20,
                ).get()
            else:
                await self._subprocess.start("waydroid session stop", flag=True, shell=False)
            return True
        except (SubprocessError, TimeoutError) as e:
            logger.error(f"Failed to stop Waydroid session: {e}")
            return False
    
    async def restart_session(self) -> bool:
        """Restart Waydroid session"""
        stop_success = await self.stop_session()
        if not stop_success:
            return False
        
        # Wait a moment for the session to fully stop
        await asyncio.sleep(1)
        
        return await self.start_session()
    
    async def show_full_ui(self) -> bool:
        """Show Waydroid full UI"""
        try:
            await self.launch_full_ui()
            return True
        except SubprocessError as e:
            logger.error(f"Failed to show Waydroid full UI: {e}")
            return False

    async def launch_full_ui(self, env: dict[str, str] | None = None) -> SubprocessJob:
        """Launch Waydroid full UI and return its job handle."""
        return await self._subprocess.start(
            "waydroid show-full-ui", flag=True, shell=False,
            env={"LC_ALL": "C", **(env or {})},
        )

    async def get_android_id(self, timeout: int = 30) -> str:
        """Wait for GSF inside one authenticated host operation and return its ID."""
        command = shlex.join([
            "pkexec", os.environ["WAYDROID_CLI_PATH"], "get_android_id", str(timeout),
        ])
        result = await self._subprocess.submit(
            command, shell=False, env={"LC_ALL": "C"},
        ).get()
        if match := re.search(r"(?m)^android_id\|([0-9]+)$", result["stdout"]):
            return match.group(1)
        raise RuntimeError("Waydroid returned no valid GSF Android ID")

    async def clear_package_data(self, packages: list[str]) -> None:
        """Clear package data for all given packages in one authenticated call."""
        if not packages:
            return
        await self._subprocess.submit(
            shlex.join(["pkexec", os.environ["WAYDROID_CLI_PATH"],
                        "clear_package_data", *packages]),
            shell=False, env={"LC_ALL": "C"},
        ).get()

    async def get_gpu_info(self) -> list[tuple[str, str, str]]:
        """Return render nodes, kernel drivers and display labels."""
        command = host_command(
            "/bin/bash", host_app_file(os.environ["WAYDROID_CLI_PATH"]), "get_gpu_info",
            env={"LC_ALL": "C"},
        )
        result = await self._subprocess.submit(
            shlex.join(command), shell=False, env={"LC_ALL": "C"}, timeout=20,
        ).get()
        devices = []
        for line in result["stdout"].splitlines():
            fields = line.split(":", 2)
            if len(fields) == 3 and fields[0].startswith("/dev/dri/"):
                devices.append((fields[0], fields[1], fields[2]))
        return devices

    async def user_unit_states(self, names: tuple[str, ...]) -> dict[str, str]:
        result = await self._subprocess.submit(
            shlex.join(host_command(
                "systemctl", "--user", "show", "-p", "Id,SubState",
                *names,
            )), shell=False, timeout=5,
        ).get()
        units = {}
        for block in result["stdout"].strip().split("\n\n"):
            fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            if "Id" in fields and "SubState" in fields:
                units[fields["Id"]] = fields["SubState"]
        return units

    async def restart_container(self, wait: bool = False) -> bool:
        """"""
        try:
            command = shlex.join(["pkexec", os.environ["WAYDROID_CLI_PATH"], "restart_container"])
            if wait:
                await self._subprocess.submit(command, flag=True, shell=False).get()
            else:
                await self._subprocess.start(command, flag=True, shell=False)
            return True
        except SubprocessError as e:
            logger.error(f"Failed to restart Waydroid container: {e}")
            return False
    
    async def upgrade(self, offline: bool = False) -> bool:
        """Upgrade Waydroid"""
        try:
            argv = ["pkexec", os.environ["WAYDROID_CLI_PATH"], "upgrade"]
            if offline:
                argv.append("-o")
            await self._subprocess.submit(shlex.join(argv), flag=True, shell=False).get()
            return True
        except SubprocessError as e:
            logger.error(f"Failed to upgrade Waydroid: {e}")
            return False


class PropertyManager:
    """
    Manager for Waydroid properties.
    
    This manager:
    - Handles both persist properties (via waydroid prop) and privileged properties (via config)
    - Provides clean interfaces for property operations
    - Returns results without managing state
    """
    
    def __init__(self):
        self._subprocess = SubprocessManager()

    async def _property_command(self, *args: str) -> str:
        result = await self._subprocess.submit(
            shlex.join(["waydroid", "prop", *args]),
            shell=False, timeout=20, env={"LC_ALL": "C"},
        ).get()
        # Waydroid prop exits 0 even when stopped (stderr) or uninitialized (stdout).
        output = result["stdout"].strip()
        if "waydroid session is stopped" in result["stderr"].casefold():
            raise RuntimeError(result["stderr"].strip())
        if output.casefold().startswith("waydroid is not initialized,"):
            raise RuntimeError(output)
        return output

    async def get_property(self, property_nick: str) -> str:
        """Get a Waydroid property value using waydroid prop get."""
        output = await self._property_command("get", property_nick)
        return output.replace(
            "[gbinder] Service manager /dev/binder has appeared", ""
        ).strip().split("\n")[-1]

    async def set_property(self, property_nick: str, value: str) -> None:
        """Set a Waydroid property value using waydroid prop set."""
        await self._property_command("set", property_nick, value)
    
    async def get_all_persist_properties(self, param_specs: list[ParamSpec]) -> dict[str, str]:
        """Get all persist properties in parallel"""
        if not param_specs:
            return {}

        async def get_prop(p: ParamSpec):
            return (p.get_name(), await self.get_property(p.get_nick()))

        results = await asyncio.gather(*(get_prop(p) for p in param_specs))
        return dict(results)


class ConfigManager:
    """
    Manager for Waydroid configuration files.
    
    This manager:
    - Handles privileged properties that require config file modification
    - Provides clean interfaces for config operations
    - Returns results without managing state
    """
    
    def __init__(self):
        self._subprocess: SubprocessManager = SubprocessManager()
        self._config_cache: configparser.ConfigParser | None = None

    async def detect_images_path(self) -> str:
        """Probe candidate host directories for Waydroid images."""
        probe = """
            image_exists() { [ -f "$1" ] || [ -b "$1" ]; }
            for dir do
                if image_exists "$dir/system.img" && image_exists "$dir/vendor.img"; then
                    printf '%s\\n' "$dir"
                    break
                fi
            done
        """
        try:
            result = await self._subprocess.submit(
                shlex.join(host_command(
                    "sh", "-c", probe, "waydroid-images",
                    "/etc/waydroid-extra/images", "/usr/share/waydroid-extra/images",
                )), shell=False, timeout=5,
            ).get()
            if path := result["stdout"].strip():
                return path
        except (OSError, SubprocessError, TimeoutError) as error:
            logger.warning("Could not locate host-provided Waydroid images: %s", error)
        return "/var/lib/waydroid/images"
    
    def load_config(self, config_path: str = "/var/lib/waydroid/waydroid.cfg") -> bool:
        """Load Waydroid configuration file with improved error handling"""
        try:
            # Check if config file exists
            if not os.path.exists(config_path):
                logger.warning(f"Config file does not exist: {config_path}")
                # Try to create a minimal config
                return self._create_minimal_config()

            # Check if config file is readable
            if not os.access(config_path, os.R_OK):
                logger.error(f"Config file is not readable: {config_path}")
                return False

            self._config_cache = configparser.ConfigParser()
            self._config_cache.read(config_path)

            # Verify config has required sections
            if not self._config_cache.has_section("properties"):
                logger.warning("Config missing [properties] section, adding it")
                self._config_cache.add_section("properties")

            if not self._config_cache.has_section("waydroid"):
                logger.warning("Config missing [waydroid] section, adding it")
                self._config_cache.add_section("waydroid")

            return True
        except Exception as e:
            logger.error(f"Failed to load config: {e}")
            # Try to create a minimal config as fallback
            return self._create_minimal_config()

    def _create_minimal_config(self) -> bool:
        """Create a minimal configuration as fallback"""
        try:
            logger.info("Creating minimal configuration as fallback")
            self._config_cache = configparser.ConfigParser()
            self._config_cache.add_section("properties")
            self._config_cache.add_section("waydroid")
            # Add some default waydroid settings
            self._config_cache.set("waydroid", "images_path", "/var/lib/waydroid/images")
            return True
        except Exception as e:
            logger.error(f"Failed to create minimal config: {e}")
            return False
    
    def get_privileged_property(self, property_nick: str) -> str:
        """Get a privileged property from config"""
        if not self._config_cache:
            if not self.load_config():
                return ""
        
        try:
            return self._config_cache.get("properties", property_nick, fallback="")
        except Exception as e:
            logger.error(f"Failed to get privileged property {property_nick}: {e}")
            return ""
    
    def get_all_privileged_properties(self, param_specs: list[ParamSpec]) -> dict[str, str]:
        """Get all privileged properties from config"""
        if not self._config_cache:
            if not self.load_config():
                return {}
        
        property_values = {}
        for p in param_specs:
            try:
                value = self._config_cache.get("properties", p.get_nick(), fallback="")
                property_values[p.get_name()] = value
            except Exception as e:
                logger.error(f"Failed to get privileged property {p.get_name()}: {e}")
                property_values[p.get_name()] = ""
        
        return property_values

    def get_all_waydroid_properties(self, param_specs: list[ParamSpec]) -> dict[str, str]:
        """Get all waydroid config properties from [waydroid] section"""
        if not self._config_cache:
            if not self.load_config():
                return {}

        property_values = {}
        for p in param_specs:
            try:
                value = self._config_cache.get("waydroid", p.get_nick(), fallback="")
                property_values[p.get_name()] = value
            except Exception as e:
                logger.error(f"Failed to get waydroid property {p.get_name()}: {e}")
                property_values[p.get_name()] = ""

        return property_values


    def set_waydroid_property(self, property_nick: str, raw_value: str):
        """Set a waydroid property in config (in memory only)"""
        if not self._config_cache:
            if not self.load_config():
                return
        
        if raw_value == "":
            # Remove empty properties
            self._config_cache.remove_option("waydroid", property_nick)
        else:
            self._config_cache.set("waydroid", property_nick, raw_value)

    def set_privileged_property(self, property_nick: str, raw_value: str):
        """Set a privileged property in config (in memory only)"""
        if not self._config_cache:
            if not self.load_config():
                return
        
        if raw_value == "":
            # Remove empty properties
            self._config_cache.remove_option("properties", property_nick)
        else:
            self._config_cache.set("properties", property_nick, raw_value)
    
    def set_multiple_privileged_properties(self, properties: dict[str, str]):
        """Set multiple privileged properties in config (in memory only)"""
        if not self._config_cache:
            if not self.load_config():
                logger.error("Failed to load config for setting privileged properties")
                return

        for property_nick, raw_value in properties.items():
            if raw_value == "":
                if self._config_cache.has_option("properties", property_nick):
                    self._config_cache.remove_option("properties", property_nick)
            else:
                self._config_cache.set("properties", property_nick, raw_value)

    def set_multiple_waydroid_properties(self, properties: dict[str, str]):
        """Set multiple waydroid config properties in [waydroid] section (in memory only)"""
        if not self._config_cache:
            if not self.load_config():
                logger.error("Failed to load config for setting waydroid properties")
                return

        # Ensure [waydroid] section exists
        if not self._config_cache.has_section("waydroid"):
            self._config_cache.add_section("waydroid")

        for property_nick, raw_value in properties.items():
            if raw_value == "":
                if self._config_cache.has_option("waydroid", property_nick):
                    self._config_cache.remove_option("waydroid", property_nick)
            else:
                self._config_cache.set("waydroid", property_nick, raw_value)

    # def reset_waydroid_properties(self, param_specs: list[ParamSpec]):
    #     """Reset waydroid properties to defaults"""
    #     if not self._config_cache:
    #         if not self.load_config():
    #             logger.error("Failed to load config for resetting waydroid properties")
    #             return

    #     # Ensure [waydroid] section exists
    #     if not self._config_cache.has_section("waydroid"):
    #         self._config_cache.add_section("waydroid")

    #     for p in param_specs:
    #         self._config_cache.set("waydroid", p.get_nick(), p.get_default_value())

    async def save_config(self) -> bool:
        """Save config to file using privileged access"""
        if not self._config_cache:
            logger.error("No config loaded to save")
            return False
        
        try:
            # Save to cache directory first
            cache_dir = os.path.join(GLib.get_user_cache_dir(), "waydroid-helper")
            cache_config_path = os.path.join(cache_dir, "waydroid.cfg")
            
            os.makedirs(cache_dir, exist_ok=True)
            with open(cache_config_path, "w") as f:
                self._config_cache.write(f)
            
            # Copy to system location with pkexec
            cmd = shlex.join(["pkexec", os.environ["WAYDROID_CLI_PATH"], "copy_to_var", cache_config_path, "waydroid.cfg"])
            await self._subprocess.submit(cmd, flag=True, shell=False).get()
            return True
        except SubprocessError as e:
            logger.error(f"Failed to save config: {e}")
            return False
    
    async def _image_property(self, image: str, path: str, key: str) -> str:
        if not self._config_cache and not self.load_config():
            return ""
        directory = self._config_cache.get("waydroid", "images_path", fallback="/var/lib/waydroid/images")
        reader = host_command("debugfs", "-R", f"cat {path}", os.path.join(directory, image))
        # Filter before the subprocess manager truncates long build.prop output.
        pattern = key.replace(".", r"\.")
        try:
            result = await self._subprocess.submit(
                shlex.join(reader) + f" | sed -n 's/^{pattern}=//p'", shell=True, timeout=10,
            ).get()
            return result["stdout"].strip()
        except (OSError, SubprocessError, TimeoutError) as error:
            logger.warning("Could not read %s from %s: %s", key, image, error)
            return ""

    async def get_android_version(self) -> str:
        return await self._image_property("system.img", "/system/build.prop", "ro.build.version.release")

    async def get_vendor_build(self) -> str:
        return await self._image_property("vendor.img", "/build.prop", "ro.vendor.build.version.incremental")

    # def reset_privileged_properties(self):
    #     """Reset all privileged properties to defaults (in memory only)"""
    #     if not self._config_cache:
    #         if not self.load_config():
    #             return
        
    #     # 清空 [properties] 下面的所有内容, 但保留 section
    #     for option in self._config_cache.options("properties"):
    #         self._config_cache.remove_option("properties", option)
