# Waydroid Helper

**Языки**: [English](README.md) | [中文](README_zh.md) | [Русский](README_ru.md)

Waydroid Helper - это графическое приложение, написанное на Python с использованием PyGObject. Оно предоставляет удобный способ настройки Waydroid и установки расширений, включая Magisk и трансляцию ARM.

## Установка

[Установить из Open Build Service](https://software.opensuse.org/download.html?project=home%3ACuteNeko%3Awaydroid-helper&package=waydroid-helper)

Поддерживаются openSUSE Tumbleweed, Fedora, Mageia, Debian, Ubuntu, Raspbian и Arch Linux.

## Особенности

- Настройка параметров Waydroid
- **Привязка клавиш**: Использование клавиатуры и мыши для приложений и игр на Android
  - Множество виджетов управления (кнопки, панель управления направлением, элементы управления прицеливанием, макросы)
  - Настраиваемые привязки клавиш и их расположение
  - Поддержка сложных игровых сценариев (FPS, MOBA)
  - Подробные инструкции см. в [Руководстве по привязке клавиш](docs/KEY_MAPPING.md)
- Установите расширения для Waydroid
  - [Magisk](https://github.com/HuskyDG/magisk-files/)
  - [libhoudini](https://github.com/supremegamers/vendor_intel_proprietary_houdini)
  - [libndk](https://github.com/supremegamers/vendor_google_proprietary_ndk_translation-prebuilt)
  - [OpenGapps](https://sourceforge.net/projects/opengapps/)
  - [MindTheGapps](https://github.com/MindTheGapps)
  - [MicroG](https://microg.org/)
  - [SmartDock](https://github.com/axel358/smartdock)

## Другие способы установки

### Установка Релизных сборок

1. Перейдите на страницу [releases](https://github.com/waydroid-helper/waydroid-helper/releases)
2. Загрузите соответствующий пакет для вашего дистрибутива
3. Установите пакет

### Ручная сборка и установка

Для ручной установки вам потребуется установить зависимости и создать проект с помощью Meson.

```bash
git clone https://github.com/waydroid-helper/waydroid-helper.git
cd waydroid-helper
python3 -m venv .venv
source .venv/bin/activate
pip install meson -r requirements.txt
meson setup --prefix /usr build
sudo ninja -C build install
```

## Скриншоты

![image-20241125011305536](assets/img/README/1_en.png)

![](./assets/img/README/2_en.png)
![](./assets/img/README/3_en.png)

## Документация

- **[Руководство по привязке клавиш](docs/KEY_MAPPING.md)**: Подробное руководство по использованию системы привязки клавиш для управления приложениями и играми Android с помощью клавиатуры и мыши

## Устранение неисправностей

### Общие папки не работают

Включите сервис в systemd

```
systemctl --user enable waydroid-monitor.service --now
sudo systemctl enable waydroid-mount.service --now
```

Пользователям AppImage необходимо вручную скопировать файлы конфигурации D-Bus и юнитов systemd в соответствующие системные папки, чтобы обеспечить надлежащую функциональность. Вот рекомендуемая файловая структура:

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

### Waydroid не запускается после установки microg или gapps

Если у вас возникли проблемы с тем, что waydroid не запускается после установки microg или gapps, попробуйте следующие решения:

1. **Убедитесь, что используется обычный образ**: Убедитесь, что вы используете образ по-умолчанию, а не версию gapps
2. **Полный сброс данных**: Если вышеуказанные методы по-прежнему не устраняют проблему, полностью удалите каталог `~/.local/share/waydroid/data` и повторно запустите `sudo waydroid init -f`. **Примечание**: Эта операция приведет к удалению всех данных waydroid, поэтому, пожалуйста, убедитесь, что вы создали резервную копию всей важной информации.

## Благодарности

Особая благодарность проекту [scrcpy](https://github.com/Genymobile/scrcpy). В этом проекте используются серверные компоненты scrcpy для обеспечения беспрепятственного управления устройствами Android в Waydroid. Надежный протокол связи и возможности взаимодействия с устройствами, предоставляемые scrcpy, составляют основу наших функций привязки клавиш.
