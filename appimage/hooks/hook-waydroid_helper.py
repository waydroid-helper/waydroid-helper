from pathlib import Path

from PyInstaller.utils.hooks.gi import GiModuleInfo

# PyInstaller's gi hook supplies the Python overrides for the installed
# PyGObject version. Collect the application's additional namespaces here so
# that the standard hook still runs. Meson stages our private libraries under
# usr/lib; the build script puts their typelibs first in GI_TYPELIB_PATH.
binaries, datas, hiddenimports = [], [], []
modules = [("Vte", "3.91")]
if Path("usr/lib/girepository-1.0/Casilda-1.0.typelib").is_file():
    modules.extend([("Casilda", "1.0"), ("Shumate", "1.0")])
if Path("usr/lib/waydroid-helper/gamepad/Manette-0.2.typelib").is_file():
    modules.extend([("Manette", "0.2"), ("GUdev", "1.0")])

# GTK builds may support either display backend or both.
for name in ("GdkWayland", "GdkX11"):
    info = GiModuleInfo(name, "4.0")
    if info.available:
        modules.append((name, "4.0"))

for name, version in modules:
    info = GiModuleInfo(name, version)
    libraries, files, imports = info.collect_typelib_data()
    missing = set(info.sharedlibs) - {Path(source).name for source, _ in libraries}
    if missing:
        raise RuntimeError(f"Could not bundle {name} {version} libraries: {sorted(missing)}")
    binaries.extend(libraries)
    datas.extend(files)
    hiddenimports.extend(imports)
