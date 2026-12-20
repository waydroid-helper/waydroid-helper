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

Install and initialize Waydroid on the host before using Waydroid Helper.

### 1. Package Manager (Open Build Service)

Native packages are available for **openSUSE Tumbleweed, Fedora, Mageia, Debian, Ubuntu, Raspbian, and Arch Linux**, and include all required host components automatically.

1. Open the [Open Build Service download page](https://software.opensuse.org/download.html?project=home%3ACuteNeko%3Awaydroid-helper&package=waydroid-helper).
2. Select your distribution.
3. Follow the instructions on the page to add the repository and run the corresponding commands for your package manager to install `waydroid-helper`.

### 2. Flatpak

The Flatpak bundle runs in the GNOME 51 sandbox and includes the embedded Casilda window and gamepad support out of the box.

#### Install the Flatpak bundle

1. Download `com.jaoushingan.WaydroidHelper-<arch>.flatpak` (`x86_64` or `aarch64`) from [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases).
2. Configure Flathub (for the GNOME runtime) and install the bundle from your download directory:

   ```sh
   flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
   flatpak install --user "./com.jaoushingan.WaydroidHelper-$(flatpak --default-arch).flatpak"
   ```

3. Launch Waydroid Helper from your application menu or with:

   ```sh
   flatpak run com.jaoushingan.WaydroidHelper
   ```

#### Install the host package (`waydroid-helper-host.tar.gz`)

Privileged CLI operations (such as installing or removing extensions) and shared folders require host components (`waydroid-cli`, polkit policy, D-Bus mount service, and systemd user monitor).

> **Note**: If a matching native `waydroid-helper` package is already installed via your distribution's package manager, it already provides these files—do not extract the host archive over package-managed paths.

On a writable systemd host with Waydroid, polkit, Python 3, `dbus-python`, PyGObject, `bindfs`, and `e2fsprogs` installed:

1. Download `waydroid-helper-host.tar.gz` from the same [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases) page, **or** extract the bundled copy from the installed Flatpak:

   ```sh
   flatpak run --command=cat com.jaoushingan.WaydroidHelper \
       /app/share/waydroid-helper/waydroid-helper-host.tar.gz > waydroid-helper-host.tar.gz
   ```

2. Extract the archive to `/` and enable the host services (you can inspect its contents first with `tar -tzf waydroid-helper-host.tar.gz`):

   ```sh
   sudo tar -xzf waydroid-helper-host.tar.gz -C /
   sudo systemctl daemon-reload
   sudo systemctl try-restart waydroid-mount.service
   systemctl --user daemon-reload
   systemctl --user enable waydroid-monitor.service
   systemctl --user restart waydroid-monitor.service
   ```

For building the Flatpak from source and details on sandbox permissions, see the [Flatpak build and installation guide](flatpak/README.md).

### 3. AppImage

1. Download the `.AppImage` file for your architecture (`x86_64` or `aarch64`) from [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases).
2. Make it executable and run it (replace the filename with the file you downloaded):

   ```sh
   chmod +x ./waydroid-helper.AppImage
   ./waydroid-helper.AppImage
   ```

The AppImage extracts before starting. If `/tmp` lacks space or is mounted with `noexec`, choose a writable directory on an executable filesystem with at least 400 MiB free.

```sh
cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/waydroid-helper"
mkdir -p "$cache_dir"
TMPDIR="$cache_dir" ./waydroid-helper.AppImage
```

Shared folders use the host D-Bus and systemd services. Install the [host package](#install-the-host-package-waydroid-helper-hosttargz) if your distribution package has not already installed them.

### 4. Manual Build and Installation

Install the required system and build dependencies (GTK 4, libadwaita, VTE for GTK 4, PyGObject, Meson, Ninja, gettext, adb, fakeroot, and `bindfs` for shared folders), then build and install with Meson:

```sh
git clone https://github.com/waydroid-helper/waydroid-helper.git
cd waydroid-helper
python3 -m venv .venv
source .venv/bin/activate
pip install meson -r requirements.txt
meson setup --prefix /usr build
sudo ninja -C build install
```

Both Meson options, `embedded_window` and `gamepad`, default to `auto`. Pass `-Dembedded_window=enabled` or `-Dgamepad=enabled` to require a feature, or `disabled` to omit it (see [Experimental Casilda Window](#experimental-casilda-window)).

To rebuild an existing installation:

```sh
meson setup --reconfigure build --prefix=/usr
meson compile -C build
sudo meson install -C build --no-rebuild
```

## Experimental Casilda Window

Choose **Try embedded window** in the instance's **Key Mapper** group to use Android and its key mappings in the same window. You can also run `waydroid-helper --emulator`. If the default session is already running, the window asks before restarting it. Closing the window stops the session it started.

In **Device settings → Input → Key mapper**, choose Waydroid Helper (the default) or [XtMapper](https://github.com/Xtr126/XtMapper). Only one mapper runs at a time. If XtMapper is missing, selecting it opens the extension page. The built-in editor needs extension version `2026.12.20.1` or later. Restart Waydroid after installing or updating the extension.

With XtMapper selected, open the Android app you want to map and press **F1** or click the keyboard button. You can skip creating a profile in Android. Right-click an empty spot to add a control. For a swipe, a two-point shift or a macro, select the tool and drag to draw the gesture. Click a key label to bind a physical key. Drag a control to move it. Hover over it to reveal the upper-right **×** and lower-right settings button. Mouse aim and the left-click target form one control.

**Save**, **Ctrl+S** or **F1** closes the editor and imports the profile in the background. Helper binds it to the app that was in front when editing began. When you edit a native XtMapper profile, Helper keeps the original and saves your changes to a copy named `WDH <package>`, adding a number if the name is taken. The editor opens the currently bound profile on your next visit. If the profile changed elsewhere, Helper reopens your draft and asks you to reload before saving.

Saving enables Waydroid input and automatic profile selection in XtMapper. Mapping resumes after the service restarts. Helper removes the editor overlay when editing ends. To see key hints during play, enable **Show controls in Android** in the editor settings. This setting affects all XtMapper profiles. Use **More → Open XtMapper** for the Android interface.

If XtMapper shows **Rebind a copy** while switching apps, it has stopped mapping because the selected profile lacks valid physical key bindings. To keep its layout, activate that profile in the Android interface, choose **Rebind a copy** and follow the prompts. The original stays available. For a new layout, press **F1** in the game, add controls and save.

The emulator keeps Helper and XtMapper profiles separate. While XtMapper is active, Helper suspends its keyboard, mouse and gamepad mappings, desktop input method and input recording. Switching back closes XtMapper and restores your Helper profile. This choice is available only in the embedded window.

The embedded window uses a pinned revision of [Waydroid Helper’s Casilda fork](https://github.com/waydroid-helper/casilda), based on [upstream Casilda](https://gitlab.gnome.org/jpu/casilda) 1.6.0.

Meson enables the embedded window when it can build Casilda with Meson 1.8+, GTK 4.24+, wlroots 0.20 and GObject Introspection. Gamepad input in that window uses [Waydroid Helper’s libmanette fork](https://github.com/waydroid-helper/libmanette), based on [GNOME libmanette](https://gitlab.gnome.org/GNOME/libmanette) 0.2.13. It is enabled when libevdev, libgudev and hidapi-hidraw are also available. The Flatpak bundle includes both features out of the box, and the interface shows the features included in the installed package.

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
```sh
systemctl --user enable waydroid-monitor.service --now
sudo systemctl enable waydroid-mount.service --now
```

AppImage and Flatpak users can install the services together with their executables and policy files from the [host package](#install-the-host-package-waydroid-helper-hosttargz).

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

```sh
sudo sed -i '/reboot/d' /usr/lib/waydroid/data/configs/waydroid.seccomp
sudo waydroid upgrade -o
```

## Credits

Special thanks to the [scrcpy](https://github.com/Genymobile/scrcpy) project. This project utilizes scrcpy's server component to enable seamless control of Android devices within Waydroid. The robust communication protocol and device interaction capabilities provided by scrcpy form the foundation of our key mapping features.


