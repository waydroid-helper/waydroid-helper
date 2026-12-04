# Waydroid Helper

**Language**: [English](README.md) | [中文](README_zh.md) | [Русский](README_ru.md)

Waydroid Helper is a graphical user interface application written in Python using PyGObject. It provides a user-friendly way to configure Waydroid and install extensions, including Magisk and ARM translation.

## Features

- Configure Waydroid settings
- **Key Mapper**: Keyboard and mouse mapping for Android apps and games
  - Multiple control widgets (buttons, directional pad, aim controls, macros)
  - Customizable key bindings and layouts
  - Support for complex gaming scenarios (FPS, MOBA)
  - See the [Key Mapping Guide](docs/KEY_MAPPING.md) for detailed instructions
- Install extensions for Waydroid
  - [Magisk](https://github.com/topjohnwu/Magisk)
  - ~~[Magisk](https://github.com/HuskyDG/magisk-files/)~~
  - [libhoudini](https://github.com/supremegamers/vendor_intel_proprietary_houdini)
  - [libndk](https://github.com/supremegamers/vendor_google_proprietary_ndk_translation-prebuilt)
  - [OpenGapps](https://sourceforge.net/projects/opengapps/)
  - [MindTheGapps](https://github.com/MindTheGapps)
  - [MicroG](https://microg.org/)
  - [SmartDock](https://github.com/axel358/smartdock)

## Installation

[Install from Open Build Service](https://software.opensuse.org/download.html?project=home%3ACuteNeko%3Awaydroid-helper&package=waydroid-helper)

Available for openSUSE Tumbleweed, Fedora, Mageia, Debian, Ubuntu, Raspbian and Arch Linux.

### Installing from Releases
1. Go to the [releases](https://github.com/waydroid-helper/waydroid-helper/releases) page
2. Download the appropriate package for your distribution
3. Install the package

### Flatpak

Install and initialize Waydroid on the host before launching the Helper Flatpak. Extension installation and shared folders also use host components. See the [Flatpak build and installation guide](flatpak/README.md).

### Experimental Casilda window

Choose **Try embedded window** in the instance's **Key Mapper** group to use Android and its key mappings in the same window. You can also run `waydroid-helper --emulator`. If the default session is already running, the window asks before restarting it. Closing the window stops the session it started.

The embedded window uses a pinned revision of [Waydroid Helper’s Casilda fork](https://github.com/waydroid-helper/casilda), based on [upstream Casilda](https://gitlab.gnome.org/jpu/casilda) 1.6.0.

Meson enables the embedded window when it can build Casilda with Meson 1.8+, GTK 4.24+, wlroots 0.20 and GObject Introspection. Gamepad input in that window uses [Waydroid Helper’s libmanette fork](https://github.com/waydroid-helper/libmanette), based on [GNOME libmanette](https://gitlab.gnome.org/GNOME/libmanette) 0.2.13. It is enabled when libevdev, libgudev and hidapi-hidraw are also available. The interface shows the features included in the installed package.

Both Meson options, `embedded_window` and `gamepad`, default to `auto`. Use `enabled` to require a feature or `disabled` to omit it.

To rebuild an existing installation:

```sh
meson setup --reconfigure build --prefix=/usr
meson compile -C build
sudo meson install -C build --no-rebuild
```

### Manual Build and Installation

For manual installation, you'll need to install the dependencies and build the project using Meson.

```bash
git clone https://github.com/waydroid-helper/waydroid-helper.git
cd waydroid-helper
python3 -m venv .venv
source .venv/bin/activate
pip install meson -r requirements.txt
meson setup --prefix /usr build
sudo ninja -C build install
```

## Screenshots

![image-20241125011305536](assets/img/README/1_en.png)

![](./assets/img/README/2_en.png)
![](./assets/img/README/3_en.png)

## Documentation

- **[Key Mapping Guide](docs/KEY_MAPPING.md)**: Comprehensive guide for using the key mapping system to control Android apps and games with keyboard and mouse

## Troubleshooting

### ADB shows unauthorized and the prompt disappears in Waydroid

If `adb devices` lists your Waydroid instance as `unauthorized`, look in the **Waydroid Android window** for **Allow USB debugging?** and select **Allow**. Android uses this wording for TCP connections too.

On Waydroid running inside Droidspaces (Android 13 / LineageOS 20), the prompt can close before you can select **Allow**. In the affected setup, `adbd` listens on TCP port 5555 while `service.adb.tcp.port` is empty. SystemUI then handles the request as a USB connection and dismisses the prompt as soon as it receives the host kernel’s USB disconnected state. Trusted keys still work, while keys awaiting approval remain `unauthorized`. [SystemUI authorization dialog source](https://github.com/LineageOS/android_frameworks_base/blob/lineage-20.0/packages/SystemUI/src/com/android/systemui/usb/UsbDebuggingActivity.java)

In the **Linux terminal that runs Waydroid** (inside the Linux container for Droidspaces), use `sudo waydroid shell -- logcat -d -s UsbDebuggingActivity` to check the log. If it shows `USB disconnected, notifying service` when the prompt closes, keep the Waydroid window open, set the TCP port explicitly and reconnect the instance. Replace the example IP with the instance address from `waydroid status`.

```sh
sudo waydroid shell -- setprop service.adb.tcp.port 5555
adb disconnect 192.168.240.112:5555
adb connect 192.168.240.112:5555
```

Select **Allow** in Waydroid, then run `adb devices`. The instance should now show `device`. The port setting lasts until Android restarts. Repeat these steps if the same problem recurs.

### Shared Folders not working
Enable systemd service
```
systemctl --user enable waydroid-monitor.service --now
sudo systemctl enable waydroid-mount.service --now
```

For AppImage users, you need to manually copy the D-Bus configuration files and systemd unit files to their respective system locations to enable proper functionality. Here's the suggested file structure:

```
usr
├── lib
│   └── systemd
│       ├── system
│       │   └── waydroid-mount.service
│       └── user
│           └── waydroid-monitor.service
└── share
    ├── dbus-1
    │   ├── system.d
    │   │   └── id.waydro.Mount.conf
    │   └── system-services
    │       └── id.waydro.Mount.service

```

#### The host shows a mount but Android still shows an empty folder

Waydroid recursively bind-mounts its data directory at `/data` when the container starts. Helper mounts shared folders later, once it knows the active Android user. If the host mount containing the target's parent is `private`, Linux keeps that later mount in the host's mount namespace. Helper can report success while Android still sees the original directory. [Linux mount propagation](https://docs.kernel.org/filesystems/sharedsubtree.html)

With Waydroid running, run these read-only checks in the Linux terminal that runs Waydroid. This example uses Android user `0` and the `Download` folder. Adjust both paths for your configured share.

```sh
media="${XDG_DATA_HOME:-$HOME/.local/share}/waydroid/data/media/0"
sudo findmnt --target "$media" --output TARGET,PROPAGATION
sudo findmnt --mountpoint "$media/Download" --output TARGET,FSTYPE
sudo waydroid shell -- cat /proc/self/mountinfo | awk '$5 == "/data/media/0/Download"'
```

If the first `findmnt` shows `private`, the second shows `fuse.bindfs`, and the Android check prints nothing, the share is mounted on the host only.

### Waydroid fails to start after installing MicroG or GApps
If you encounter issues with waydroid not starting after installing microg or gapps, try the following solutions:

1. **Ensure vanilla image usage**: Confirm that you are using a vanilla image instead of a gapps version
2. **Complete data reset**: If the above methods still don't resolve the issue, completely remove the `~/.local/share/waydroid/data` directory and re-run `sudo waydroid init -f`. **Note**: This operation will delete all waydroid data, so please ensure you have backed up any important information.

### ZygiskNext / ReZygisk not working

In some cases, ZygiskNext or ReZygisk may fail to function inside Waydroid.

These modules rely on SuperCall, a kernel-side IOCTL interface installed through a reboot kprobe hook. Waydroid's default seccomp profile blocks the reboot syscall, which prevents the SuperCall interface from being initialized.

Remove the reboot rule from the Waydroid seccomp configuration and then apply the change:

```
sudo sed -i '/reboot/d' /usr/lib/waydroid/data/configs/waydroid.seccomp
sudo waydroid upgrade -o
```

## Credits

Special thanks to the [scrcpy](https://github.com/Genymobile/scrcpy) project. This project utilizes scrcpy's server component to enable seamless control of Android devices within Waydroid. The robust communication protocol and device interaction capabilities provided by scrcpy form the foundation of our key mapping features.


