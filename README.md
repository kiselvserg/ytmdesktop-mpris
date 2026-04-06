# ytmdesktop-mpris

An MPRIS bridge for [YouTube Music Desktop App](https://github.com/ytmdesktop/ytmdesktop). Provides a D-Bus service compatible with MPRIS, allowing playback control through standard Linux tools (playerctl, media keys, GNOME/KDE applets, plasmusic-toolbar).

🇷🇺 [Читать на русском](README_ru.md)

## Features

- **MPRIS-compatible interface** — D-Bus service `org.mpris.MediaPlayer2.ytmdesktop_mpris`
- **Track metadata** — title, artist, album, cover art, duration
- **Playback control** — Play, Pause, Next, Previous, Volume
- **Automatic authorization** — via ytmdesktop Companion API
- **State polling** — metadata refresh every 5 seconds

## Dependencies

- Python 3
- `dbus-python`
- `PyGObject` (gi.repository)
- `requests`
- `python-socketio[client]` (for real-time WebSocket updates)

### Installation

```bash
# Ubuntu/Debian
sudo apt install python3-dbus python3-gi python3-requests python3-pip
pip install python-socketio[client]

# or via pip
pip install dbus-python PyGObject requests python-socketio[client]
```

## Running

```bash
# Basic launch (WebSocket with polling fallback)
python3 ytmdesktop-mpris.py

# Force HTTP polling instead of WebSocket
python3 ytmdesktop-mpris.py --poll

# With custom port
python3 ytmdesktop-mpris.py --port 9863

# With verbose logging
python3 ytmdesktop-mpris.py -v
```

### Arguments

| Argument | Description | Default |
|----------|-------------|---------|
| `--port` | ytmdesktop Companion Server port | `9863` |
| `--service-name` | MPRIS service name | `org.mpris.MediaPlayer2.ytmdesktop_mpris` |
| `-v, --verbose` | Verbose logging | `False` |
| `--poll` | Force HTTP polling instead of WebSocket | `False` |

## Usage

```bash
# Control via playerctl (name with underscores)
playerctl --player=ytmdesktop_mpris play-pause
playerctl --player=ytmdesktop_mpris next
playerctl --player=ytmdesktop_mpris volume 0.5

# Check status
playerctl --player=ytmdesktop_mpris status
playerctl --player=ytmdesktop_mpris metadata
```

## Authorization Setup

### First-time Authorization

1. In YTMDesktop, open **Settings → Integrations**
2. Enable **Enable Companion Authorization**
3. Launch the bridge: `python3 ytmdesktop-mpris.py`
4. The log will show an authorization code and a confirmation prompt:

```
INFO - No saved token found, requesting authorization...
INFO - Got authorization code: 5527
INFO - Please click 'Allow' in the YTMDesktop popup (waiting 15s)...
```

5. Click **Allow** in the YTMDesktop popup
6. The token will be saved to `~/.config/ytmdesktop-mpris.token`

```
INFO - Authorization successful! Token saved.
INFO - MPRIS player object created
INFO - MPRIS bridge started!
```

### Re-authorization

> ⚠️ **Important:** YTMDesktop automatically disables "Enable Companion Authorization" after each successful authorization.

To obtain a new token (e.g., after deleting the token file):

1. Re-enable **Enable Companion Authorization** in YTMDesktop settings
2. Restart the bridge

### Token Storage

- File: `~/.config/ytmdesktop-mpris.token`
- The token is **persistent** — it does not expire unless revoked in YTMDesktop settings
- On each startup, the bridge loads and uses the saved token

### If Authorization is Disabled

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

The bridge uses the ytmdesktop Companion Server API. For full API endpoints see [ytmdesktop Companion API source files](https://github.com/ytmdesktop/ytmdesktop/tree/development/src/main/integrations/companion-server).

## MPRIS Protocol

The bridge implements the [MPRIS](https://specifications.freedesktop.org/mpris/latest/) standard via D-Bus.

### Interface `org.mpris.MediaPlayer2.Player`

#### Properties

| Property | Type | Description |
|----------|------|-------------|
| `PlaybackStatus` | String | `Playing`, `Paused`, `Stopped` |
| `Position` | Int64 | Position in microseconds |
| `Volume` | Double | Volume `0.0`–`1.0` |
| `Metadata` | Dict | Track metadata (below) |
| `CanPlay`, `CanPause`, `CanStop`, `CanGoNext`, `CanGoPrevious` | Boolean | Capabilities |
| `CanChangeVolume` | Boolean | Volume support |

#### Metadata (dictionary `a{sv}`)

| Key | Type | Description |
|-----|------|-------------|
| `xesam:title` | String | Track title |
| `xesam:artist` | Array of String | Artist(s) |
| `xesam:album` | String | Album |
| `mpris:artUrl` | URI (String) | Cover art URL |
| `mpris:length` | Int64 | Duration in microseconds |
| `mpris:trackid` | ObjectPath | Track ID |

#### Methods

`Play()`, `Pause()`, `PlayPause()`, `Stop()`, `Next()`, `Previous()`

#### Signals

`PropertiesChanged(interface, changed_props, invalidated_props)` — `org.freedesktop.DBus.Properties` interface

### Interface `org.mpris.MediaPlayer2`

| Property | Value |
|----------|-------|
| `Identity` | `YTMDesktop MPRIS Bridge` |
| `DesktopEntry` | `youtube-music-desktop-app` |

### plasmusic-toolbar Compatibility

plasmusic-toolbar uses KDE's `Mpris2Model`, which expects:

- `xesam:artist` as an **array of strings** (`as`), not a single string
- `mpris:artUrl` for cover art display
- `mpris:length` for track duration
- `mpris:trackid` for track identification

This bridge correctly formats all fields for compatibility.

## Architecture

```
┌─────────────────────────────────────────────┐
│         MPRIS Clients                       │
│  (playerctl, GNOME media, plasmusic-toolbar)│
└─────────────────┬───────────────────────────┘
                  │ D-Bus
                  ▼
┌─────────────────────────────────────────────┐
│         MPRISPlayer                         │
│  - Handles MPRIS methods                    │
│  - Emits PropertiesChanged                  │
│  - Stores state                             │
└─────────────────┬───────────────────────────┘
                  │ HTTP polling (5s)
                  ▼
┌─────────────────────────────────────────────┐
│    YouTube Music Desktop App                │
│    (Companion API: localhost:9863)          │
└─────────────────────────────────────────────┘
```

## Files

| File | Description |
|------|-------------|
| `ytmdesktop-mpris.py` | Main script |
| `~/.config/ytmdesktop-mpris.token` | Token cache (auto-created) |

## Application Constants

| Constant | Value |
|----------|-------|
| `APP_ID` | `ytmdesktop-mpris` |
| `APP_NAME` | `MPRIS Bridge` |
| `APP_VERSION` | `1.0.0` |
| `DEFAULT_COMPANION_PORT` | `9863` |

## Notes

- Companion Server must be enabled in YTMDesktop settings
- "Enable Companion Authorization" is **automatically disabled** after each successful authorization
- For re-authorization, re-enable the option and restart the bridge
- playerctl uses the underscored name: `ytmdesktop_mpris` (D-Bus does not allow hyphens)
- The MPRIS service is registered as `org.mpris.MediaPlayer2.ytmdesktop_mpris` (override with `--service-name`)
