# Waydroid Helper Flatpak

The UI, key mapper, Casilda compositor, gamepad backend, ADB client, map widget
and extension builder run in the GNOME 51 sandbox. Waydroid itself must be
installed and initialized on the host. Install the matching host integration
for privileged CLI operations and shared folders.

## Install a release

Download the bundle for your host architecture from the [OBS download directory](https://download.opensuse.org/repositories/home:/CuteNeko:/waydroid-helper/openSUSE_Tumbleweed/).
The bundles work on distributions with Flatpak support.
With Flathub configured for the GNOME runtime, install it from your download directory:

```sh
flatpak install --user "./com.jaoushingan.WaydroidHelper-$(flatpak --default-arch).flatpak"
```

The matching `waydroid-helper-host.tar.gz` is in the same directory. [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases) also carries the versioned releases.

## Build and install

From the source checkout, on the architecture you intend to run:

```sh
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user flathub org.gnome.Sdk//51 org.gnome.Platform//51
flatpak/build.sh
flatpak install --user .build/flatpak/dist/com.jaoushingan.WaydroidHelper-$(flatpak --default-arch).flatpak
```

## Host integration

A matching native Waydroid Helper installation already provides the host
components. For a Flatpak-only setup, the build produces
`waydroid-helper-host.tar.gz` alongside the bundle. A copy is also included
inside the Flatpak. To extract it from an installed app:

```sh
flatpak run --command=cat com.jaoushingan.WaydroidHelper \
    /app/share/waydroid-helper/waydroid-helper-host.tar.gz > waydroid-helper-host.tar.gz
```

The archive supplies the host CLI, its polkit policy, the D-Bus mount service
and the systemd user monitor. It uses the same host paths as the native
package. Install it only when those paths are unowned by the distribution's
Waydroid Helper package. On a writable systemd host with Waydroid, polkit,
Python 3, dbus-python, PyGObject, bindfs and e2fsprogs installed:

```sh
tar -tzf waydroid-helper-host.tar.gz
sudo tar -xzf waydroid-helper-host.tar.gz -C /
sudo systemctl daemon-reload
sudo systemctl try-restart waydroid-mount.service
systemctl --user daemon-reload
systemctl --user enable waydroid-monitor.service
systemctl --user restart waydroid-monitor.service
flatpak run com.jaoushingan.WaydroidHelper
```

The self-distributed build uses `flatpak-spawn --host` for Waydroid session
management, the optional Cage launcher, host scripts and the authenticated
`/usr/bin/waydroid-cli`. This permission allows running commands as the host
user. Administrative operations still require host polkit authorization.
Native and Flatpak installs share the extension installation records, mapping
profiles and layout files for the same Waydroid instance. Downloads and logs
use the app-specific cache. Extensions build with fakeroot inside the sandbox.
Shared folder mounting requires bindfs. The external Weston script and the
configurable Cage launcher use their respective host executables.
