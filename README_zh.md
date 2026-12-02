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
  - [Magisk](https://github.com/HuskyDG/magisk-files/)
  - [libhoudini](https://github.com/supremegamers/vendor_intel_proprietary_houdini)
  - [libndk](https://github.com/supremegamers/vendor_google_proprietary_ndk_translation-prebuilt)
  - [OpenGapps](https://sourceforge.net/projects/opengapps/)
  - [MindTheGapps](https://github.com/MindTheGapps)
  - [MicroG](https://microg.org/)
  - [SmartDock](https://github.com/axel358/smartdock)

## 安装

[从 Open Build Service 安装](https://software.opensuse.org/download.html?project=home%3ACuteNeko%3Awaydroid-helper&package=waydroid-helper)

支持 openSUSE Tumbleweed、Fedora、Mageia、Debian、Ubuntu、Raspbian 和 Arch Linux。

### 从发布版本安装
1. 前往[发布页面](https://github.com/waydroid-helper/waydroid-helper/releases)
2. 下载适合您发行版的软件包
3. 安装软件包


### Casilda 内嵌窗口（测试版）

在实例详情的「按键映射器」中点击「试用内嵌窗口」，即可在同一个窗口中使用 Android 和按键映射。也可以运行 `waydroid-helper --emulator`。如果默认会话正在运行，窗口会先询问是否重启该会话。关闭内嵌窗口会停止它启动的会话。

内嵌窗口使用 [Waydroid Helper 维护的 Casilda 分支](https://github.com/waydroid-helper/casilda)，基于 [GNOME GitLab 上的上游 Casilda](https://gitlab.gnome.org/jpu/casilda) 1.6.0，构建时固定到具体提交。

构建环境具备 Meson 1.8+、GTK 4.24+、wlroots 0.20 和 GObject Introspection 时，默认启用内嵌窗口。窗口内的手柄输入使用 [Waydroid Helper 维护的 libmanette](https://github.com/waydroid-helper/libmanette)，基于 [GNOME libmanette](https://gitlab.gnome.org/GNOME/libmanette) 0.2.13。同时具备 libevdev、libgudev 和 hidapi-hidraw 时，默认启用手柄。界面只显示当前安装包提供的入口。

Meson 选项 `embedded_window` 和 `gamepad` 默认为 `auto`，设为 `enabled` 可要求构建对应功能，设为 `disabled` 可关闭。

重新构建已有的安装：

```sh
meson setup --reconfigure build --prefix=/usr
meson compile -C build
sudo meson install -C build --no-rebuild
```

### 手动构建和安装

对于手动安装，您需要安装依赖项并使用 Meson 构建项目。

```bash
git clone https://github.com/waydroid-helper/waydroid-helper.git
cd waydroid-helper
python3 -m venv .venv
source .venv/bin/activate
pip install meson -r requirements.txt
meson setup --prefix /usr build
sudo ninja -C build install
```

## 截图

![image-20241125011305536](assets/img/README/1_en.png)

![](./assets/img/README/2_en.png)
![](./assets/img/README/3_en.png)

## 文档

- **[按键映射指南](docs/KEY_MAPPING_zh.md)**：使用按键映射系统通过键盘和鼠标控制 Android 应用和游戏的综合指南

## 故障排除

### 共享文件夹不工作
启用 systemd 服务
```
systemctl --user enable waydroid-monitor.service --now
sudo systemctl enable waydroid-mount.service --now
```

对于 AppImage 用户，您需要手动将 D-Bus 配置文件和 systemd 单元文件复制到各自的系统位置以启用正确的功能。建议的文件结构如下：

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
### 安装 microg 或 gapps 后 waydroid 无法启动
如果在安装 microg 或 gapps 后遇到 waydroid 无法启动的问题，请尝试以下解决方案：

1. **确保使用 vanilla 镜像**：确认您正在使用 vanilla 的 image 而不是 gapps 版本
2. **完全重置数据**：如果上述方法仍然无法解决问题，请完全清除 `~/.local/share/waydroid/data` 目录，然后重新执行 `sudo waydroid init -f`. **注意**：此操作将删除所有 waydroid 数据，请确保已备份重要信息。


## 致谢

特别感谢 [scrcpy](https://github.com/Genymobile/scrcpy) 项目。本项目使用了 scrcpy 的服务器组件来实现对 Waydroid 中 Android 设备的无缝控制。scrcpy 提供的强大通信协议和设备交互能力为我们的按键映射奠定了基础。
