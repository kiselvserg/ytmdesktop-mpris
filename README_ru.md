# ytmdesktop-mpris

MPRIS-мост для [YouTube Music Desktop App](https://github.com/ytmdesktop/ytmdesktop). Создаёт D-Bus сервис, совместимый с MPRIS, позволяя управлять воспроизведением через стандартные Linux-инструменты (playerctl, медиа-клавиши, GNOME/KDE апплеты, plasmusic-toolbar).

🇺🇸 [Read in English](README.md)

## Возможности

- **MPRIS-совместимый интерфейс** — D-Bus сервис `org.mpris.MediaPlayer2.ytmdesktop_mpris`
- **Метаданные трека** — название, исполнитель, альбом, обложка, длительность
- **Управление воспроизведением** — Play, Pause, Next, Previous, Volume
- **Автоматическая авторизация** — через Companion API ytmdesktop
- **Polling состояния** — обновление метаданных каждые 5 секунд

## Зависимости

- Python 3
- `dbus-python`
- `PyGObject` (gi.repository)
- `requests`
- `python-socketio[client]` (для обновлений через WebSocket)

### Установка

```bash
# Ubuntu/Debian
sudo apt install python3-dbus python3-gi python3-requests python3-pip
pip install python-socketio[client]

# или через pip
pip install dbus-python PyGObject requests python-socketio[client]
```

## Запуск

```bash
# Базовый запуск (WebSocket с fallback на polling)
python3 ytmdesktop-mpris.py

# Принудительный HTTP polling вместо WebSocket
python3 ytmdesktop-mpris.py --poll

# С указанием порта
python3 ytmdesktop-mpris.py --port 9863

# С подробным логированием
python3 ytmdesktop-mpris.py -v
```

### Аргументы

| Аргумент | Описание | По умолчанию |
|----------|----------|--------------|
| `--port` | Порт Companion API ytmdesktop | `9863` |
| `--service-name` | Имя MPRIS сервиса | `org.mpris.MediaPlayer2.ytmdesktop_mpris` |
| `-v, --verbose` | Подробное логирование | `False` |
| `--poll` | Принудительный HTTP polling вместо WebSocket | `False` |

## Использование

```bash
# Управление через playerctl (имя с подчёркиванием)
playerctl --player=ytmdesktop_mpris play-pause
playerctl --player=ytmdesktop_mpris next
playerctl --player=ytmdesktop_mpris volume 0.5

# Проверка статуса
playerctl --player=ytmdesktop_mpris status
playerctl --player=ytmdesktop_mpris metadata
```

## Настройка авторизации

### Первая авторизация

1. В YTMDesktop откройте **Settings → Companion Server**
2. Включите **Enable Companion Authorization**
3. Запустите мост: `python3 ytmdesktop-mpris.py`
4. В логе появится код авторизации и запрос на подтверждение:

```
INFO - No saved token found, requesting authorization...
INFO - Got authorization code: 5527
INFO - Please click 'Allow' in the YTMDesktop popup (waiting 15s)...
```

5. Нажмите **Allow** в появившемся окне YTMDesktop
6. Токен сохранится в `~/.config/ytmdesktop-mpris.token`

```
INFO - Authorization successful! Token saved.
INFO - MPRIS player object created
INFO - MPRIS bridge started!
```

### Повторная авторизация

> ⚠️ **Важно:** YTMDesktop автоматически отключает «Enable Companion Authorization» после каждой успешной авторизации.

Для получения нового токена (например, после удаления файла токена):

1. Снова включите **Enable Companion Authorization** в настройках YTMDesktop
2. Запустите мост заново

### Хранение токена

- Файл: `~/.config/ytmdesktop-mpris.token`
- Токен **постоянный** — не истекает, пока не будет отозван в настройках YTMDesktop
- При каждом запуске мост загружает сохранённый токен и использует его

### Если авторизация отключена

```
ERROR - ============================================================
ERROR - AUTHORIZATION IS DISABLED in ytmdesktop
ERROR -
ERROR - Please enable it in YTMDesktop settings:
ERROR -   Settings > Companion Server > Enable Companion Authorization
ERROR -
ERROR - After enabling, restart the bridge.
ERROR - ============================================================
```

## Companion Server API

ytmdesktop-mpris использует Companion Server API ytmdesktop. Все эндпоинты см. в [исходных файлах ytmdesktop Companion API](https://github.com/ytmdesktop/ytmdesktop/tree/development/src/main/integrations/companion-server).

## MPRIS Protocol

ytmdesktop-mpris реализует стандарт [MPRIS](https://specifications.freedesktop.org/mpris/latest/) через D-Bus.

### Интерфейс `org.mpris.MediaPlayer2.Player`

#### Свойства

| Свойство | Тип | Описание |
|----------|-----|----------|
| `PlaybackStatus` | String | `Playing`, `Paused`, `Stopped` |
| `Position` | Int64 | Позиция в микросекундах |
| `Volume` | Double | Громкость `0.0`–`1.0` |
| `Metadata` | Dict | Метаданные трека (ниже) |
| `CanPlay`, `CanPause`, `CanStop`, `CanGoNext`, `CanGoPrevious` | Boolean | Возможности |
| `CanChangeVolume` | Boolean | Поддержка громкости |

#### Metadata (словарь `a{sv}`)

| Ключ | Тип | Описание |
|------|-----|----------|
| `xesam:title` | String | Название трека |
| `xesam:artist` | Array of String | Исполнитель(и) |
| `xesam:album` | String | Альбом |
| `mpris:artUrl` | URI (String) | URL обложки |
| `mpris:length` | Int64 | Длительность в микросекундах |
| `mpris:trackid` | ObjectPath | ID трека |

#### Методы

`Play()`, `Pause()`, `PlayPause()`, `Stop()`, `Next()`, `Previous()`

#### Сигналы

`PropertiesChanged(interface, changed_props, invalidated_props)` — интерфейс `org.freedesktop.DBus.Properties`

### Интерфейс `org.mpris.MediaPlayer2`

| Свойство | Значение |
|----------|----------|
| `Identity` | `YTMDesktop MPRIS Bridge` |
| `DesktopEntry` | `youtube-music-desktop-app` |

### plasmusic-toolbar совместимость

plasmusic-toolbar использует KDE `Mpris2Model`, который ожидает:

- `xesam:artist` как **массив строк** (`as`), а не одна строка
- `mpris:artUrl` для отображения обложки
- `mpris:length` для длительности
- `mpris:trackid` для идентификации трека

Этот мост корректно формирует все поля для совместимости.

## Архитектура

```
┌─────────────────────────────────────────────┐
│         MPRIS Clients                       │
│  (playerctl, GNOME media, plasmusic-toolbar)│
└─────────────────┬───────────────────────────┘
                  │ D-Bus
                  ▼
┌─────────────────────────────────────────────┐
│         MPRISPlayer                         │
│  - Обрабатывает MPRIS методы                │
│  - Эмитит PropertiesChanged                 │
│  - Хранит состояние                         │
└─────────────────┬───────────────────────────┘
                  │ HTTP polling (5s)
                  ▼
┌─────────────────────────────────────────────┐
│    YouTube Music Desktop App                │
│    (Companion API: localhost:9863)          │
└─────────────────────────────────────────────┘
```

## Файлы

| Файл | Описание |
|------|----------|
| `ytmdesktop-mpris.py` | Основной скрипт |
| `~/.config/ytmdesktop-mpris.token` | Кэш токена (создаётся автоматически) |

## Константы приложения

| Константа | Значение |
|-----------|----------|
| `APP_ID` | `ytmdesktop-mpris` |
| `APP_NAME` | `MPRIS Bridge` |
| `APP_VERSION` | `1.0.0` |
| `DEFAULT_COMPANION_PORT` | `9863` |

## Примечания

- Companion Server должен быть включён в настройках YTMDesktop
- «Enable Companion Authorization» **автоматически отключается** после каждой успешной авторизации
- Для повторной авторизации нужно снова включить эту опцию и перезапустить мост
- playerctl использует имя с подчёркиванием: `ytmdesktop_mpris` (D-Bus не допускает дефисов)
- MPRIS сервис регистрируется как `org.mpris.MediaPlayer2.ytmdesktop_mpris` (переопределяется через `--service-name`)
