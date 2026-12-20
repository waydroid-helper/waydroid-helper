# Waydroid Helper

**语言**: [English](README.md) | [中文](README_zh.md) | [Русский](README_ru.md)

Waydroid Helper 是一个使用 Python 和 PyGObject 编写的图形用户界面应用程序。它提供了一种用户友好的方式来配置 Waydroid 并安装扩展，包括 Magisk 和 ARM 兼容层。

## 功能特性

- 配置 Waydroid 设置
- **按键映射系统**：为 Android 应用和游戏提供键盘和鼠标映射
  - 多种控制组件（按钮、方向键盘、瞄准控制、宏）
  - 可自定义的按键绑定和布局
  - 支持复杂的游戏场景（FPS、MOBA）
  - 查看[按键映射指南](docs/KEY_MAPPING_zh.md)获取详细说明
- 为 Waydroid 安装扩展
  - [Magisk](https://github.com/topjohnwu/Magisk)
  - ~~[Magisk](https://github.com/HuskyDG/magisk-files/)~~
  - [libhoudini](https://github.com/supremegamers/vendor_intel_proprietary_houdini)
  - [libndk](https://github.com/supremegamers/vendor_google_proprietary_ndk_translation-prebuilt)
  - [OpenGapps](https://sourceforge.net/projects/opengapps/)
  - [MindTheGapps](https://github.com/MindTheGapps)
  - [MicroG](https://microg.org/)
  - [SmartDock](https://github.com/axel358/smartdock)

## 安装

在使用 Waydroid Helper 之前，请先在宿主机上安装并初始化 Waydroid。

### 1. 通过包管理器安装（Open Build Service）

原生软件包支持 **openSUSE Tumbleweed、Fedora、Mageia、Debian、Ubuntu、Raspbian 和 Arch Linux**，并会自动包含所需的宿主组件。

1. 打开 [Open Build Service 下载页面](https://software.opensuse.org/download.html?project=home%3ACuteNeko%3Awaydroid-helper&package=waydroid-helper)。
2. 在页面中找到并选择你使用的 Linux 发行版。
3. 按照页面提示添加软件源，并执行对应包管理器的命令安装 `waydroid-helper`。

### 2. Flatpak

Flatpak 版运行在 GNOME 51 沙盒环境中，默认内置 Casilda 内嵌窗口和手柄支持。

#### 安装 Flatpak 包

1. 前往 [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases) 下载对应架构（`x86_64` 或 `aarch64`）的 `com.jaoushingan.WaydroidHelper-<arch>.flatpak`。
2. 添加 Flathub 源（用于获取 GNOME 运行时），并在下载目录中执行以下命令安装：

   ```sh
   flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
   flatpak install --user "./com.jaoushingan.WaydroidHelper-$(flatpak --default-arch).flatpak"
   ```

3. 通过应用启动器或以下命令运行：

   ```sh
   flatpak run com.jaoushingan.WaydroidHelper
   ```

#### 安装宿主包（`waydroid-helper-host.tar.gz`）

安装/卸载扩展、执行需要提权的 CLI 操作以及使用共享文件夹，需要安装宿主组件（包含 `waydroid-cli`、polkit 策略、D-Bus 挂载服务和 systemd 用户监控服务）。

> **注意**：如果宿主机已通过发行版包管理器安装了对应版本的原生 `waydroid-helper` 软件包，则已具备这些宿主组件，请勿使用宿主包覆盖包管理器管理的文件。

在已安装 Waydroid、polkit、Python 3、`dbus-python`、PyGObject、`bindfs` 和 `e2fsprogs` 的可写 systemd 宿主机上：

1. 从同一 [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases) 页面下载 `waydroid-helper-host.tar.gz`，**或者**直接从已安装的 Flatpak 中提取内置副本：

   ```sh
   flatpak run --command=cat com.jaoushingan.WaydroidHelper \
       /app/share/waydroid-helper/waydroid-helper-host.tar.gz > waydroid-helper-host.tar.gz
   ```

2. 将宿主包解压到根目录 `/` 并启用宿主服务（解压前可先运行 `tar -tzf waydroid-helper-host.tar.gz` 检查文件列表）：

   ```sh
   sudo tar -xzf waydroid-helper-host.tar.gz -C /
   sudo systemctl daemon-reload
   sudo systemctl try-restart waydroid-mount.service
   systemctl --user daemon-reload
   systemctl --user enable waydroid-monitor.service
   systemctl --user restart waydroid-monitor.service
   ```

如需从源码构建 Flatpak 或了解沙盒权限详情，请参阅 [Flatpak 构建与安装指南](flatpak/README.md)。

### 3. AppImage

1. 前往 [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases) 下载对应架构（`x86_64` 或 `aarch64`）的 `.AppImage` 文件。
2. 赋予可执行权限并运行（请将文件名替换为实际下载的文件名）：

   ```sh
   chmod +x ./waydroid-helper.AppImage
   ./waydroid-helper.AppImage
   ```

AppImage 会先解包再启动。如果 `/tmp` 空间不足或以 `noexec` 挂载，请在可执行的文件系统上选一个可写目录，预留至少 400 MiB。

```sh
cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/waydroid-helper"
mkdir -p "$cache_dir"
TMPDIR="$cache_dir" ./waydroid-helper.AppImage
```

共享文件夹使用宿主机的 D-Bus 和 systemd 服务。若发行版软件包尚未提供这些服务，请[安装宿主包](#安装宿主包waydroid-helper-hosttargz)。

### 4. 手动构建和安装

请先安装所需的系统和构建依赖（GTK 4、libadwaita、VTE for GTK 4、PyGObject、Meson、Ninja、gettext、adb、fakeroot，使用共享文件夹还需 `bindfs`），然后使用 Meson 构建并安装：

```sh
git clone https://github.com/waydroid-helper/waydroid-helper.git
cd waydroid-helper
python3 -m venv .venv
source .venv/bin/activate
pip install meson -r requirements.txt
meson setup --prefix /usr build
sudo ninja -C build install
```

Meson 选项 `embedded_window` 和 `gamepad` 默认为 `auto`，传入 `-Dembedded_window=enabled` 或 `-Dgamepad=enabled` 可强制启用对应功能，设为 `disabled` 可关闭（详见 [Casilda 内嵌窗口（测试版）](#casilda-内嵌窗口测试版)）。

重新构建已有的安装：

```sh
meson setup --reconfigure build --prefix=/usr
meson compile -C build
sudo meson install -C build --no-rebuild
```

## Casilda 内嵌窗口（测试版）

在实例详情的“按键映射器”中点击“试用内嵌窗口”，即可在同一个窗口中使用 Android 和按键映射。也可以运行 `waydroid-helper --emulator`。如果默认会话正在运行，窗口会先询问是否重启该会话。关闭内嵌窗口会停止它启动的会话。

在“设备设置 → 输入 → 按键映射方案”中选择 Waydroid Helper（默认）或 [XtMapper](https://github.com/Xtr126/XtMapper)。两套映射互斥。首次选择 XtMapper 时，若尚未安装扩展，Helper 会打开安装页。内嵌编辑器需要 `2026.12.20.1` 或更高版本的 XtMapper 扩展。安装或更新后请重启 Waydroid。

选择 XtMapper 后，打开要映射的 Android 应用，按 **F1** 或点击工具栏的键盘按钮进入编辑。可以跳过 Android 端的新建方案提示。在空白处右键添加控件。添加双向滑动、双键换位或录制宏时，选好工具后拖动画出轨迹。点击键名再按下实体键即可改键，拖动控件即可移动。鼠标悬停或选中后，点击右上角的 **×** 删除，点击右下角的齿轮调整设置。鼠标瞄准和左键开火属于同一个控件。

点击“保存”、按 **Ctrl+S** 或 **F1** 会退出编辑并在后台导入键位。Helper 会把方案绑定到进入编辑时的应用。编辑已有的 XtMapper 原生方案时，Helper 会保留原件，在名为 `WDH <包名>` 的副本中保存修改。若名称已被占用，副本名称会加上序号。再次编辑时会打开当前绑定的方案。若其他窗口修改过方案，Helper 会保留编辑内容并提示重新打开，避免覆盖新配置。

保存时，Helper 会在 XtMapper 中启用 Waydroid 输入模式和自动切换方案。映射服务重启后，映射恢复生效。退出编辑后，Helper 会移除编辑层。要在游戏中显示按键提示，可在编辑器设置中打开“在 Android 中显示键位提示”。这项设置对所有 XtMapper 方案生效。通过“更多 → 打开 XtMapper”可进入 Android 端界面。

如果切换应用时看到“Rebind a copy”提示，说明当前方案缺少有效的实体键绑定，XtMapper 已停止映射。要沿用原布局，请在 Android 端的 XtMapper 中手动启用该方案，选择“Rebind a copy”，按提示给副本重新绑键。原方案会保留。要重新配置，直接在游戏中按 **F1**，添加控件后保存即可。

Helper 和 XtMapper 的键位配置相互独立。启用 XtMapper 期间，Helper 的键鼠映射、手柄映射、桌面输入法和输入录制会暂停。切回 Waydroid Helper 会关闭 XtMapper 并恢复原来的 Helper 配置。此选项仅适用于内嵌窗口。

内嵌窗口使用 [Waydroid Helper 维护的 Casilda 分支](https://github.com/waydroid-helper/casilda)，基于 [GNOME GitLab 上的上游 Casilda](https://gitlab.gnome.org/jpu/casilda) 1.6.0，构建时固定到具体提交。

构建环境具备 Meson 1.8+、GTK 4.24+、wlroots 0.20 和 GObject Introspection 时，默认启用内嵌窗口。窗口内的手柄输入使用 [Waydroid Helper 维护的 libmanette](https://github.com/waydroid-helper/libmanette)，基于 [GNOME libmanette](https://gitlab.gnome.org/GNOME/libmanette) 0.2.13。同时具备 libevdev、libgudev 和 hidapi-hidraw 时，默认启用手柄。Flatpak 版默认内置这两项功能，界面只会显示当前安装包提供的入口。

## 截图

![image-20241125011305536](assets/img/README/1_en.png)

![](./assets/img/README/2_en.png)
![](./assets/img/README/3_en.png)

## 文档

- **[按键映射指南](docs/KEY_MAPPING_zh.md)**：使用按键映射系统通过键盘和鼠标控制 Android 应用和游戏的综合指南

## 故障排除

### ADB 显示 unauthorized，Waydroid 里看不到授权窗口

`adb devices` 显示 Waydroid 实例为 `unauthorized` 时，先查看 **Waydroid 的 Android 窗口**。如果能看到“允许 USB 调试吗？”，点击“允许”即可。即使通过 TCP 连接，Android 也会使用这个标题。

在 Droidspaces 中运行的 Waydroid（Android 13 / LineageOS 20）上，授权框可能一闪就消失。此时 `adbd` 已通过 TCP 5555 监听，但 `service.adb.tcp.port` 仍为空。SystemUI 因此按 USB 连接处理授权请求，收到宿主内核报告的 USB 断开状态后立即关闭弹窗。已获授权的密钥仍可连接，需要确认的密钥会一直显示 `unauthorized`。[SystemUI 授权窗口源码](https://github.com/LineageOS/android_frameworks_base/blob/lineage-20.0/packages/SystemUI/src/com/android/systemui/usb/UsbDebuggingActivity.java)

在**运行 Waydroid 的 Linux 终端**里（使用 Droidspaces 时即容器内的终端），可用 `sudo waydroid shell -- logcat -d -s UsbDebuggingActivity` 查看日志。如果弹窗消失时出现 `USB disconnected, notifying service`，保持 Waydroid 窗口打开，显式设置 TCP 端口并重连该实例。将示例 IP 换成 `waydroid status` 显示的实例地址。

```sh
sudo waydroid shell -- setprop service.adb.tcp.port 5555
adb disconnect 192.168.240.112:5555
adb connect 192.168.240.112:5555
```

在 Waydroid 弹窗中点击“允许”，再运行 `adb devices`，该实例应显示为 `device`。端口属性只对本次 Android 启动有效。重启后若再次遇到相同问题，可重复上述步骤。

### 共享文件夹不工作
启用 systemd 服务
```sh
systemctl --user enable waydroid-monitor.service --now
sudo systemctl enable waydroid-mount.service --now
```

AppImage 和 Flatpak 用户可通过[宿主包](#安装宿主包waydroid-helper-hosttargz)安装服务、可执行文件和策略文件。

#### 宿主显示已挂载，Android 里的目录仍然是空的

Waydroid 启动容器时会把数据目录递归绑定挂载到 Android 的 `/data`。Helper 要等到识别出当前 Android 用户之后，才挂载共享文件夹。如果宿主上目标父目录所在挂载的传播属性是 `private`，Linux 就只在宿主的挂载命名空间中记录这次新增挂载。此时 Helper 会报告成功，Android 看到的仍是原来的目录。[Linux 挂载传播文档](https://docs.kernel.org/filesystems/sharedsubtree.html)

保持 Waydroid 运行，在启动 Waydroid 的 Linux 终端执行以下只读检查。示例使用 Android 用户 `0` 的 `Download` 目录，请按实际共享配置调整宿主和 Android 两边的路径。

```sh
media="${XDG_DATA_HOME:-$HOME/.local/share}/waydroid/data/media/0"
sudo findmnt --target "$media" --output TARGET,PROPAGATION
sudo findmnt --mountpoint "$media/Download" --output TARGET,FSTYPE
sudo waydroid shell -- cat /proc/self/mountinfo | awk '$5 == "/data/media/0/Download"'
```

如果第一条 `findmnt` 显示 `private`，第二条显示 `fuse.bindfs`，而 Android 的检查没有输出，就说明共享目录已在宿主挂载，但这次挂载没有传播进 Android。

### 安装 MicroG 或 GApps 后 Waydroid 无法启动
如果在安装 MicroG 或 GApps 后遇到 Waydroid 无法启动的问题，请尝试以下解决方案：

1. **确保使用 vanilla 镜像**：确认您正在使用 vanilla 的 image 而不是 gapps 版本
2. **完全重置数据**：如果上述方法仍然无法解决问题，请完全清除 `~/.local/share/waydroid/data` 目录，然后重新执行 `sudo waydroid init -f`。**注意**：此操作将删除所有 Waydroid 数据，请确保已备份重要信息。

### ZygiskNext / ReZygisk 无法工作

在某些情况下，ZygiskNext 或 ReZygisk 可能无法在 Waydroid 中正常工作。

这些模块依赖 SuperCall，它是通过 `reboot` 系统调用的 kprobe 钩子安装的内核侧 IOCTL 接口。Waydroid 默认的 seccomp 配置拦截了 `reboot` 系统调用，导致 SuperCall 接口无法初始化。

从 Waydroid 的 seccomp 配置中移除 `reboot` 规则并应用更改：

```sh
sudo sed -i '/reboot/d' /usr/lib/waydroid/data/configs/waydroid.seccomp
sudo waydroid upgrade -o
```

## 致谢

特别感谢 [scrcpy](https://github.com/Genymobile/scrcpy) 项目。本项目使用了 scrcpy 的服务器组件来实现对 Waydroid 中 Android 设备的无缝控制。scrcpy 提供的强大通信协议和设备交互能力为我们的按键映射奠定了基础。
