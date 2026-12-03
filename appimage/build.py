"""Freeze the staged Meson installation and assemble a Linux AppImage."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import venv


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO")
    parser.add_argument("--no-clean", action="store_true")
    parser.add_argument("-o", "--outdir", default="dist")
    args = parser.parse_args()

    # A prepared environment lets distribution builders use PyGObject and its
    # matching native libraries together. For a source build, create one local
    # environment and reuse it for PyInstaller as well as the packaging tool.
    provided = os.environ.get("APPIMAGE_BUILD_VENV")
    env_dir = Path(provided or "venv").resolve()
    python = env_dir / "bin" / "python3"
    if not provided:
        venv.create(env_dir, system_site_packages=True, with_pip=True)
        subprocess.run([python, "-m", "pip", "install", "pydeployment", "pyinstaller",
                        "-r", "requirements.txt"], check=True)
    subprocess.run([python, "-m", "pydeployment", "-y", "--venv", env_dir,
                    "--log", args.log, "-o", args.outdir, "build.spec"], check=True)
    if not provided and not args.no_clean:
        shutil.rmtree(env_dir)


if __name__ == "__main__":
    main()
