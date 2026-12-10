"""Detect the Android release from the installed Waydroid system image."""

import shlex

from . import host
from .log import logger
from .subprocess_manager import SubprocessError, SubprocessManager


_RELEASE_PROPERTY = "ro.build.version.release="
_DEBUGFS_DIRECTORIES = ("/usr/sbin", "/sbin", "/usr/local/sbin", "/usr/local/bin", "/usr/bin", "/bin")
_DEBUGFS_READ = """
    image=$1
    shift
    for dir do
        PATH="${PATH:+$PATH:}$dir"
    done
    export PATH
    if command -v debugfs >/dev/null 2>&1; then
        exec debugfs -R 'cat /system/build.prop' -- "$image"
    fi
    printf '%s\\n' 'debugfs was not found on PATH or in the standard executable directories' >&2
    exit 127
"""


def _android_release(build_prop: str) -> str:
    for line in build_prop.splitlines():
        if line.startswith(_RELEASE_PROPERTY):
            if release := line[len(_RELEASE_PROPERTY):].strip():
                return release
    return ""


async def get_image_android_version(image_path: str, subprocess: SubprocessManager) -> str:
    # Resolve and execute debugfs in the same environment. For Flatpak both
    # operations must happen on the host, where /usr/sbin and the image live.
    command = host.host_command(
        "/bin/sh", "-c", _DEBUGFS_READ, "waydroid-debugfs", image_path,
        *_DEBUGFS_DIRECTORIES,
    )
    try:
        result = await subprocess.submit(shlex.join(command), timeout=10).get()
        if release := _android_release(result["stdout"]):
            return release
        # debugfs can report an image or file error on stderr and still exit 0.
        logger.warning("debugfs returned no Android release for %r: %s", image_path, result["stderr"].strip())
    except (OSError, SubprocessError, TimeoutError, UnicodeError) as error:
        logger.warning("debugfs could not read Android release from %r: %s", image_path, error)
    return ""
