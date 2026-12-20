# Waydroid Helper

**Языки**: [English](README.md) | [中文](README_zh.md) | [Русский](README_ru.md)

Waydroid Helper - это графическое приложение, написанное на Python с использованием PyGObject. Оно предоставляет удобный способ настройки Waydroid и установки расширений, включая Magisk и трансляцию ARM.

## Особенности

- Настройка параметров Waydroid
- **Привязка клавиш**: Использование клавиатуры и мыши для приложений и игр на Android
  - Множество виджетов управления (кнопки, панель управления направлением, элементы управления прицеливанием, макросы)
  - Настраиваемые привязки клавиш и их расположение
  - Поддержка сложных игровых сценариев (FPS, MOBA)
  - Подробные инструкции см. в [Руководстве по привязке клавиш](docs/KEY_MAPPING.md)
- Установите расширения для Waydroid
  - [Magisk](https://github.com/topjohnwu/Magisk)
  - ~~[Magisk](https://github.com/HuskyDG/magisk-files/)~~
  - [libhoudini](https://github.com/supremegamers/vendor_intel_proprietary_houdini)
  - [libndk](https://github.com/supremegamers/vendor_google_proprietary_ndk_translation-prebuilt)
  - [OpenGapps](https://sourceforge.net/projects/opengapps/)
  - [MindTheGapps](https://github.com/MindTheGapps)
  - [MicroG](https://microg.org/)
  - [SmartDock](https://github.com/axel358/smartdock)

## Установка

Перед использованием Waydroid Helper установите и инициализируйте Waydroid на хосте.

### 1. Через менеджер пакетов (Open Build Service)

Нативные пакеты доступны для **openSUSE Tumbleweed, Fedora, Mageia, Debian, Ubuntu, Raspbian и Arch Linux** и автоматически включают все необходимые хостовые компоненты.

1. Откройте [страницу загрузки Open Build Service](https://software.opensuse.org/download.html?project=home%3ACuteNeko%3Awaydroid-helper&package=waydroid-helper).
2. Выберите свой дистрибутив Linux.
3. Следуйте инструкциям на странице, чтобы добавить репозиторий и выполнить соответствующие команды менеджера пакетов для установки `waydroid-helper`.

### 2. Flatpak

Сборка Flatpak работает в песочнице GNOME 51 и из коробки включает встроенное окно Casilda и поддержку геймпадов.

#### Установка пакета Flatpak

1. Скачайте `com.jaoushingan.WaydroidHelper-<arch>.flatpak` (`x86_64` или `aarch64`) со страницы [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases).
2. Добавьте репозиторий Flathub (для среды выполнения GNOME) и установите скачанный пакет из каталога загрузки:

   ```sh
   flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
   flatpak install --user "./com.jaoushingan.WaydroidHelper-$(flatpak --default-arch).flatpak"
   ```

3. Запустите Waydroid Helper из меню приложений или командой:

   ```sh
   flatpak run com.jaoushingan.WaydroidHelper
   ```

#### Установка хостового пакета (`waydroid-helper-host.tar.gz`)

Для привилегированных операций CLI (например, установки и удаления расширений) и работы общих папок требуются хостовые компоненты (`waydroid-cli`, политика polkit, служба монтирования D-Bus и пользовательская служба мониторинга systemd).

> **Примечание**: Если на хосте уже установлен нативный пакет `waydroid-helper` той же версии из менеджера пакетов вашего дистрибутива, эти компоненты уже присутствуют — не перезаписывайте управляемые пакетным менеджером файлы этим архивом.

На системе с systemd, доступной для записи, с установленными Waydroid, polkit, Python 3, `dbus-python`, PyGObject, `bindfs` и `e2fsprogs`:

1. Скачайте `waydroid-helper-host.tar.gz` с той же страницы [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases) **или** извлеките встроенную копию из установленного Flatpak:

   ```sh
   flatpak run --command=cat com.jaoushingan.WaydroidHelper \
       /app/share/waydroid-helper/waydroid-helper-host.tar.gz > waydroid-helper-host.tar.gz
   ```

2. Распакуйте архив в `/` и включите хостовые службы (предварительно можно просмотреть содержимое архива командой `tar -tzf waydroid-helper-host.tar.gz`):

   ```sh
   sudo tar -xzf waydroid-helper-host.tar.gz -C /
   sudo systemctl daemon-reload
   sudo systemctl try-restart waydroid-mount.service
   systemctl --user daemon-reload
   systemctl --user enable waydroid-monitor.service
   systemctl --user restart waydroid-monitor.service
   ```

Инструкции по сборке Flatpak из исходного кода и подробности о разрешениях песочницы см. в [руководстве по Flatpak](flatpak/README.md).

### 3. AppImage

1. Скачайте файл `.AppImage` для вашей архитектуры (`x86_64` или `aarch64`) со страницы [GitHub Releases](https://github.com/waydroid-helper/waydroid-helper/releases).
2. Сделайте файл исполняемым и запустите его (подставьте имя скачанного файла):

   ```sh
   chmod +x ./waydroid-helper.AppImage
   ./waydroid-helper.AppImage
   ```

AppImage распаковывается перед запуском. Если в `/tmp` мало места или он смонтирован с `noexec`, выберите доступный для записи каталог на файловой системе, где разрешён запуск программ. Оставьте не менее 400 МиБ свободного места.

```sh
cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/waydroid-helper"
mkdir -p "$cache_dir"
TMPDIR="$cache_dir" ./waydroid-helper.AppImage
```

Для общих папок нужны службы D-Bus и systemd на хосте. Установите [хостовый пакет](#установка-хостового-пакета-waydroid-helper-hosttargz), если эти службы ещё не установлены пакетом дистрибутива.

### 4. Ручная сборка и установка

Установите необходимые системные зависимости и инструменты сборки (GTK 4, libadwaita, VTE для GTK 4, PyGObject, Meson, Ninja, gettext, adb, fakeroot, а также `bindfs` для общих папок), затем соберите и установите проект с помощью Meson:

```sh
git clone https://github.com/waydroid-helper/waydroid-helper.git
cd waydroid-helper
python3 -m venv .venv
source .venv/bin/activate
pip install meson -r requirements.txt
meson setup --prefix /usr build
sudo ninja -C build install
```

Обе опции Meson, `embedded_window` и `gamepad`, по умолчанию имеют значение `auto`. Передайте `-Dembedded_window=enabled` или `-Dgamepad=enabled`, чтобы сделать функцию обязательной, либо `disabled`, чтобы отключить её (см. [Встроенное окно Casilda (тестовая версия)](#встроенное-окно-casilda-тестовая-версия)).

Для пересборки существующей установки:

```sh
meson setup --reconfigure build --prefix=/usr
meson compile -C build
sudo meson install -C build --no-rebuild
```

## Встроенное окно Casilda (тестовая версия)

В группе **Привязка клавиш** на странице экземпляра нажмите **Попробовать** в пункте «Встроенное окно Waydroid (тестовая версия)», чтобы использовать Android и привязку клавиш в одном окне. Также можно запустить `waydroid-helper --emulator`. Если сессия по умолчанию уже запущена, окно предварительно спросит о её перезапуске. Закрытие окна останавливает запущенную им сессию.

В разделе **Настройки устройства → Ввод** выберите Waydroid Helper или [XtMapper](https://github.com/Xtr126/XtMapper). Одновременно работает только один из них. Каждый хранит свои профили отдельно. Для встроенного редактора требуется расширение XtMapper версии `2026.12.20.1` или новее. После установки или обновления расширения перезапустите Waydroid.

Откройте приложение Android и нажмите **F1** или кнопку с клавиатурой. Щёлкните правой кнопкой мыши по свободному месту, чтобы добавить элемент. Для привязки щёлкните по названию клавиши и нажмите нужную физическую клавишу. Перетащите элемент, чтобы переместить его. Кнопка **×** удаляет элемент, а шестерёнка открывает его настройки.

Нажмите **Сохранить**, **Ctrl+S** или **F1**. Helper закроет редактор и в фоновом режиме привяжет профиль к приложению, открытому в начале редактирования. Если вы редактируете исходный профиль XtMapper, Helper сохранит изменения в копии `WDH <имя пакета>` и добавит номер, если имя занято. При сохранении включаются режим ввода Waydroid и автоматическое переключение профилей. Отображение подсказок в Android настраивается сразу для всех профилей XtMapper.

Встроенное окно использует зафиксированную ревизию [форка Casilda от Waydroid Helper](https://github.com/waydroid-helper/casilda), основанного на [оригинальном Casilda](https://gitlab.gnome.org/jpu/casilda) 1.6.0.

Meson включает встроенное окно автоматически, когда может собрать Casilda при наличии Meson 1.8+, GTK 4.24+, wlroots 0.20 и GObject Introspection. Ввод с геймпада в этом окне использует [форк libmanette от Waydroid Helper](https://github.com/waydroid-helper/libmanette), основанный на [GNOME libmanette](https://gitlab.gnome.org/GNOME/libmanette) 0.2.13, и включается при наличии libevdev, libgudev и hidapi-hidraw. Сборка Flatpak включает обе функции из коробки, а интерфейс отображает возможности, доступные в установленном пакете.

## Скриншоты

![image-20241125011305536](assets/img/README/1_en.png)

![](./assets/img/README/2_en.png)
![](./assets/img/README/3_en.png)

## Документация

- **[Руководство по привязке клавиш](docs/KEY_MAPPING.md)**: Подробное руководство по использованию системы привязки клавиш для управления приложениями и играми Android с помощью клавиатуры и мыши

## Устранение неисправностей

### ADB показывает unauthorized, а запрос на подтверждение исчезает в Waydroid

Если `adb devices` отображает экземпляр Waydroid со статусом `unauthorized`, проверьте **окно Waydroid Android** на наличие диалога «Разрешить отладку по USB?» и нажмите «Разрешить». Android использует эту формулировку и для TCP-подключений.

В Waydroid, запущенном внутри Droidspaces (Android 13 / LineageOS 20), диалог может закрываться до того, как вы успеете нажать «Разрешить». В таком окружении `adbd` слушает TCP-порт 5555, в то время как свойство `service.adb.tcp.port` остаётся пустым. Из-за этого SystemUI обрабатывает запрос как USB-подключение и сразу закрывает окно, получив от ядра хоста состояние отключения USB. Ранее доверенные ключи продолжают работать, а новые ключи остаются в состоянии `unauthorized`. [Исходный код диалога авторизации SystemUI](https://github.com/LineageOS/android_frameworks_base/blob/lineage-20.0/packages/SystemUI/src/com/android/systemui/usb/UsbDebuggingActivity.java)

В **терминале Linux, где запущен Waydroid** (при использовании Droidspaces — внутри контейнера Linux), выполните `sudo waydroid shell -- logcat -d -s UsbDebuggingActivity`. Если при исчезновении окна в журнале появляется `USB disconnected, notifying service`, оставьте окно Waydroid открытым, явно задайте TCP-порт и переподключите экземпляр. Замените IP-адрес в примере адресом экземпляра из вывода `waydroid status`.

```sh
sudo waydroid shell -- setprop service.adb.tcp.port 5555
adb disconnect 192.168.240.112:5555
adb connect 192.168.240.112:5555
```

Нажмите «Разрешить» в окне Waydroid, затем выполните `adb devices` — экземпляр должен отобразиться со статусом `device`. Настройка порта действует до перезапуска Android; если проблема повторится после перезагрузки, выполните эти шаги снова.

### Общие папки не работают

Включите сервис в systemd

```sh
systemctl --user enable waydroid-monitor.service --now
sudo systemctl enable waydroid-mount.service --now
```

Пользователи AppImage и Flatpak могут установить службы, исполняемые файлы и политики из [хостового пакета](#установка-хостового-пакета-waydroid-helper-hosttargz).

#### На хосте монтирование видно, но в Android каталог по-прежнему пуст

При запуске контейнера Waydroid рекурсивно выполняет bind-монтирование каталога данных в `/data`. Helper монтирует общие папки позже, после определения активного пользователя Android. Если точка монтирования на хосте, содержащая родительский каталог, имеет режим распространения `private`, Linux сохраняет новое монтирование только в пространстве имён монтирования хоста. При этом Helper сообщает об успехе, но Android по-прежнему видит исходный каталог. [Документация по распространению монтирований в Linux](https://docs.kernel.org/filesystems/sharedsubtree.html)

При запущенном Waydroid выполните следующие проверки (только чтение) в терминале Linux, из которого запущен Waydroid. В примере используются пользователь Android `0` и папка `Download` — скорректируйте пути под вашу общую папку.

```sh
media="${XDG_DATA_HOME:-$HOME/.local/share}/waydroid/data/media/0"
sudo findmnt --target "$media" --output TARGET,PROPAGATION
sudo findmnt --mountpoint "$media/Download" --output TARGET,FSTYPE
sudo waydroid shell -- cat /proc/self/mountinfo | awk '$5 == "/data/media/0/Download"'
```

Если первая команда `findmnt` выводит `private`, вторая — `fuse.bindfs`, а проверка внутри Android ничего не выводит, значит общая папка смонтирована только на хосте и не распространяется в Android.

### Waydroid не запускается после установки MicroG или GApps

Если у вас возникли проблемы с тем, что Waydroid не запускается после установки MicroG или GApps, попробуйте следующие решения:

1. **Убедитесь, что используется обычный образ**: Убедитесь, что вы используете образ vanilla, а не версию gapps
2. **Полный сброс данных**: Если вышеуказанные методы по-прежнему не устраняют проблему, полностью удалите каталог `~/.local/share/waydroid/data` и повторно запустите `sudo waydroid init -f`. **Примечание**: Эта операция приведёт к удалению всех данных Waydroid, поэтому убедитесь, что вы создали резервную копию всей важной информации.

### ZygiskNext / ReZygisk не работают

В некоторых случаях ZygiskNext или ReZygisk могут не работать внутри Waydroid.

Эти модули используют SuperCall — интерфейс IOCTL на стороне ядра, устанавливаемый через kprobe-перехват системного вызова `reboot`. Стандартный профиль seccomp в Waydroid блокирует вызов `reboot`, что не позволяет инициализировать интерфейс SuperCall.

Удалите правило `reboot` из конфигурации seccomp Waydroid и примените изменения:

```sh
sudo sed -i '/reboot/d' /usr/lib/waydroid/data/configs/waydroid.seccomp
sudo waydroid upgrade -o
```

## Благодарности

Особая благодарность проекту [scrcpy](https://github.com/Genymobile/scrcpy). В этом проекте используются серверные компоненты scrcpy для обеспечения беспрепятственного управления устройствами Android в Waydroid. Надежный протокол связи и возможности взаимодействия с устройствами, предоставляемые scrcpy, составляют основу наших функций привязки клавиш.
