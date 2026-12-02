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


