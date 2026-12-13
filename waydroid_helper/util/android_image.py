"""Read build properties from the installed Waydroid system and vendor images."""

import shlex

from . import host
from .log import logger
from .subprocess_manager import SubprocessError, SubprocessManager


_DEBUGFS_DIRECTORIES = ("/usr/sbin", "/sbin", "/usr/local/sbin", "/usr/local/bin", "/usr/bin", "/bin")
_DEBUGFS_READ = """
    image=$1
    property_file=$2
    shift 2
    for dir do
        PATH="${PATH:+$PATH:}$dir"
    done
    export PATH
    if command -v debugfs >/dev/null 2>&1; then
        exec debugfs -R "cat $property_file" -- "$image"
    fi
    printf '%s\\n' 'debugfs was not found on PATH or in the standard executable directories' >&2
    exit 127
"""


async def _image_property(
    image_path: str, property_file: str, key: str, subprocess: SubprocessManager
) -> str:
    if not image_path:
        return ""
    # Resolve and execute debugfs in the same environment. For Flatpak both
    # operations must happen on the host, where /usr/sbin and the image live.
    command = host.host_command(
        "/bin/sh", "-c", _DEBUGFS_READ, "waydroid-debugfs", image_path,
        property_file, *_DEBUGFS_DIRECTORIES,
    )
    try:
        result = await subprocess.submit(shlex.join(command), timeout=10).get()
        for line in result["stdout"].splitlines():
            name, _, value = line.partition("=")
            if name == key and value.strip():
                return value.strip()
        # debugfs can report an image or file error on stderr and still exit 0.
        logger.warning("debugfs returned no %s for %r: %s", key, image_path, result["stderr"].strip())
    except (OSError, SubprocessError, TimeoutError, UnicodeError) as error:
        logger.warning("debugfs could not read %s from %r: %s", key, image_path, error)
    return ""


async def get_image_android_version(image_path: str, subprocess: SubprocessManager) -> str:
    return await _image_property(
        image_path, "/system/build.prop", "ro.build.version.release", subprocess
    )


async def get_image_vendor_build(image_path: str, subprocess: SubprocessManager) -> str:
    return await _image_property(
        image_path, "/build.prop", "ro.vendor.build.version.incremental", subprocess
    )
