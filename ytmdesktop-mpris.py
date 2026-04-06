#!/usr/bin/env python3
"""
ytmdesktop-mpris - MPRIS bridge for YouTube Music Desktop App

Author: Sergey Kiselev <kiselvserg@gmail.com>
"""

import argparse
import json
import logging
import os
import signal
import sys
import threading
import time

import dbus
import dbus.service
import dbus.mainloop.glib
from gi.repository import GLib

try:
    import requests
except ImportError:
    print("Please install requests: pip install requests")
    sys.exit(1)

try:
    import socketio
except ImportError:
    print("Please install socketio-client: pip install python-socketio[client]")
    sys.exit(1)

TOKEN_FILE = os.path.expanduser("~/.config/ytmdesktop-mpris.token")
DEFAULT_COMPANION_PORT = 9863
MPRIS_SERVICE_NAME = "org.mpris.MediaPlayer2.ytmdesktop_mpris"
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"

APP_ID = "ytmdesktop-mpris"
APP_NAME = "MPRIS Bridge"
APP_VERSION = "1.0.0"


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("ytmdesktop-mpris")


def load_token():
    """Load saved token from file"""
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, 'r') as f:
                data = json.load(f)
                return data.get('token'), data.get('time', 0)
        except:
            pass
    return None, 0


def save_token(token):
    """Save token to file"""
    try:
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        with open(TOKEN_FILE, 'w') as f:
            json.dump({'token': token, 'time': time.time()}, f)
    except Exception as e:
        logger.warning(f"Could not save token: {e}")


class MPRISPlayer(dbus.service.Object):

    def __init__(self, bus_name, port: int, mainloop=None):
        self.port = port
        self.base_url = f"http://localhost:{port}"
        self.ws_url = f"http://127.0.0.1:{port}"  # Use IPv4 to avoid DNS issues
        self.mainloop = mainloop
        self._volume: float = 0.5
        self._playback_status: str = "Stopped"
        self._token = None
        self._token_time = 0
        self._track_title: str = ""
        self._track_artist: str = ""
        self._track_album: str = ""
        self._track_art_url: str = ""
        self._position: int = 0
        self._length: int = 0
        self._shuffle: bool = False
        self._loop_status: str = "None"  # None, Track, Playlist
        self._initial_props_sent: bool = False  # track if initial signal was sent
        self._use_websocket: bool = True  # prefer WebSocket over polling
        self._sio = None  # Socket.IO client instance
        self._last_update_time: float = 0  # throttle state updates
        self._throttle_interval: float = 1.0  # min seconds between state updates

        dbus.service.Object.__init__(self, bus_name, MPRIS_OBJECT_PATH)
        logger.info("MPRISPlayer initialized")

        # Request auth immediately on startup
        logger.info(f"Requesting initial auth (app: '{APP_NAME}', id: '{APP_ID}', v{APP_VERSION})...")
        self._request_auth()

        # Send initial PropertiesChanged BEFORE connecting to ensure GUI clients
        # that connect early get proper initial state
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {
                "CanControl": dbus.Boolean(True),
                "CanPlay": dbus.Boolean(True),
                "CanPause": dbus.Boolean(True),
                "CanStop": dbus.Boolean(True),
                "CanGoNext": dbus.Boolean(True),
                "CanGoPrevious": dbus.Boolean(True),
                "CanSeek": dbus.Boolean(True),
                "CanChangeVolume": dbus.Boolean(True),
                "PlaybackStatus": dbus.String("Stopped"),
                "Metadata": dbus.Dictionary(
                    {"mpris:trackid": dbus.ObjectPath("/org/mpris/MediaPlayer2/Track/0")},
                    signature="sv"
                ),
                "Volume": dbus.Double(0.5),
                "Shuffle": dbus.Boolean(False),
                "LoopStatus": dbus.String("None"),
            },
            []
        )

        # Try WebSocket first (preferred), fall back to polling
        if self._use_websocket:
            threading.Thread(target=self._connect_websocket, daemon=True).start()
        else:
            threading.Thread(target=self._poll_track_info, daemon=True).start()

    def _build_metadata(self):
        """Build MPRIS Metadata dictionary for plasmusic-toolbar compatibility"""
        metadata = {
            "xesam:title": dbus.String(self._track_title),
            "xesam:artist": dbus.Array(
                [dbus.String(a) for a in [self._track_artist] if a],
                signature="s"
            ),
            "xesam:album": dbus.String(self._track_album),
        }
        if self._track_art_url:
            metadata["mpris:artUrl"] = dbus.String(self._track_art_url)
        if self._length > 0:
            metadata["mpris:length"] = dbus.Int64(self._length * 1000000)
        metadata["mpris:trackid"] = dbus.ObjectPath(
            "/org/mpris/MediaPlayer2/Track/1" if self._track_title else "/org/mpris/MediaPlayer2/Track/0"
        )
        return dbus.Dictionary(metadata, signature="sv")

    def _request_auth(self):
        """Request auth token from ytmdesktop (called on startup)"""
        # Try to load saved token
        if not self._token:
            self._token, self._token_time = load_token()

        # If we have a saved token, use it — ytmdesktop tokens are persistent
        if self._token:
            logger.info(f"Using saved token (age: {time.time() - self._token_time:.0f}s)")
            return self._token

        # No token exists — request new one
        logger.info("No saved token found, requesting authorization...")
        for attempt in range(3):
            try:
                code_resp = requests.post(
                    f"{self.base_url}/api/v1/auth/requestcode",
                    json={"appId": APP_ID, "appVersion": APP_VERSION, "appName": APP_NAME},
                    timeout=10,
                )
                code = code_resp.json().get("code")

                if not code or code == "AUTHORIZATION_DISABLED":
                    logger.error("=" * 60)
                    logger.error("AUTHORIZATION IS DISABLED in ytmdesktop")
                    logger.error("")
                    logger.error("Please enable it in YTMDesktop settings:")
                    logger.error("  Settings > Companion Server > Enable Companion Authorization")
                    logger.error("")
                    logger.error("After enabling, restart the bridge.")
                    logger.error("=" * 60)
                    if self.mainloop:
                        logger.info("Stopping MPRIS mainloop...")
                        self.mainloop.quit()
                    return None

                logger.info(f"Got authorization code: {code}")
                logger.info(f"Please click 'Allow' in the YTMDesktop popup (waiting {15 + attempt * 5}s)...")

                time.sleep(15 + attempt * 5)

                token_resp = requests.post(
                    f"{self.base_url}/api/v1/auth/request",
                    json={"appId": APP_ID, "appVersion": APP_VERSION, "appName": APP_NAME, "code": code},
                    timeout=10,
                )
                token = token_resp.json().get("token")

                if token:
                    self._token = token
                    self._token_time = time.time()
                    save_token(token)
                    logger.info("Authorization successful! Token saved.")
                    return self._token
                else:
                    logger.warning(f"Token request failed: {token_resp.text}")

            except Exception as e:
                logger.warning(f"Auth attempt {attempt+1} failed: {e}")
                continue

        logger.error("All authorization attempts failed")

    def _get_token(self):
        """Get auth token for API calls"""
        if not self._token:
            self._token, self._token_time = load_token()
        return self._token

    def _process_state(self, data: dict):
        """Process state update (from WebSocket or polling) and emit MPRIS signals"""
        # Throttle: skip updates if too frequent (unless track/status changed)
        now = time.time()
        if now - self._last_update_time < self._throttle_interval:
            # Still check for track change or status change to not skip important updates
            player = data.get("player", {})
            video = data.get("video", {})
            track_state = player.get("trackState", 0)
            new_status = "Playing" if track_state == 1 else "Paused"
            video_details = video or {}
            new_title = video_details.get("title", "") or ""
            if not new_title and track_state == 0:
                new_status = "Stopped"
            if (new_title == self._track_title and new_status == self._playback_status):
                return  # Skip — no meaningful change

        self._last_update_time = now

        logger.debug(f"State update: {json.dumps(data)[:500]}")

        player = data.get("player", {})
        video = data.get("video", {})
        queue = player.get("queue", {})
        queue_items = queue.get("items", []) if queue else []

        # Use video field for track metadata - more reliable
        video_details = video or {}
        new_title = video_details.get("title", "") or ""
        new_artist = video_details.get("author", "") or ""
        new_album = video_details.get("album", "") or ""

        # Get thumbnails from video or queue
        thumbnails = video_details.get("thumbnails", [])
        if not thumbnails and queue_items:
            current_item = queue_items[0]
            thumbnail_details = current_item.get("thumbnailDetails", {}) or current_item.get("thumbnail", {})
            thumbnails = thumbnail_details.get("thumbnails", [])
        new_art_url = thumbnails[-1].get("url", "") if thumbnails else ""

        if new_title:
            logger.info(f"Track: {new_title} - {new_artist}")

        # Get playback state
        track_state = player.get("trackState", 0)
        new_status = "Playing" if track_state == 1 else "Paused"

        # Get volume
        new_volume = player.get("volume", 20) / 100.0

        # Get position and length
        video_progress = player.get("videoProgress", 0)
        new_position = int(video_progress)
        new_length = int(video_details.get("durationSeconds", 0) or 0)

        # Get shuffle and loop status
        new_shuffle = queue.get("autoplay", False) if queue else False
        repeat_mode = queue.get("repeatMode", 0) if queue else 0
        repeat_map = {0: "None", 1: "Playlist", 2: "Track"}
        new_loop_status = repeat_map.get(repeat_mode, "None")

        # Check for no track playing
        if not new_title and track_state == 0:
            new_status = "Stopped"

        # Check if anything changed
        changed_props = {}
        if (new_title != self._track_title or
            new_artist != self._track_artist or
            new_status != self._playback_status):

            self._track_title = new_title
            self._track_artist = new_artist
            self._track_album = new_album
            self._track_art_url = new_art_url
            self._playback_status = new_status
            self._position = new_position
            self._length = new_length

            changed_props["Metadata"] = self._build_metadata()
            changed_props["PlaybackStatus"] = dbus.String(self._playback_status)

        if new_position != self._position:
            self._position = new_position
            changed_props["Position"] = dbus.Int64(self._position * 1000000)

        if new_volume != self._volume:
            self._volume = new_volume
            changed_props["Volume"] = dbus.Double(self._volume)

        if new_shuffle != self._shuffle:
            self._shuffle = new_shuffle
            changed_props["Shuffle"] = dbus.Boolean(self._shuffle)

        if new_loop_status != self._loop_status:
            self._loop_status = new_loop_status
            changed_props["LoopStatus"] = dbus.String(self._loop_status)

        # Emit PropertiesChanged if anything changed
        if changed_props:
            self.PropertiesChanged(
                "org.mpris.MediaPlayer2.Player",
                changed_props,
                []
            )

        # On first successful update, send full initial signal so GUI clients
        # that may have already connected get all properties including Can*
        if not self._initial_props_sent:
            self._initial_props_sent = True
            logger.info("Sending initial PropertiesChanged signal to notify GUI clients")
            self.PropertiesChanged(
                "org.mpris.MediaPlayer2.Player",
                {
                    "CanControl": dbus.Boolean(True),
                    "CanPlay": dbus.Boolean(True),
                    "CanPause": dbus.Boolean(True),
                    "CanStop": dbus.Boolean(True),
                    "CanGoNext": dbus.Boolean(True),
                    "CanGoPrevious": dbus.Boolean(True),
                    "CanSeek": dbus.Boolean(True),
                    "CanChangeVolume": dbus.Boolean(True),
                    "PlaybackStatus": dbus.String(self._playback_status),
                    "Metadata": self._build_metadata(),
                    "Shuffle": dbus.Boolean(self._shuffle),
                    "LoopStatus": dbus.String(self._loop_status),
                    "Volume": dbus.Double(self._volume),
                },
                []
            )

    def _connect_websocket(self):
        """Connect to ytmdesktop via Socket.IO for real-time state updates"""
        token = self._get_token()
        if not token:
            logger.warning("No token available, falling back to polling")
            self._use_websocket = False
            threading.Thread(target=self._poll_track_info, daemon=True).start()
            return

        self._sio = socketio.Client(
            reconnection=True,
            reconnection_attempts=0,  # infinite reconnection
            reconnection_delay=5,
            reconnection_delay_max=30,
        )

        @self._sio.event
        def connect():
            logger.info("WebSocket connected to ytmdesktop realtime API")

        @self._sio.event
        def disconnect():
            logger.warning("WebSocket disconnected from ytmdesktop")

        @self._sio.event
        def connect_error(data):
            logger.warning(f"WebSocket connection error: {data}")
            logger.info("Falling back to HTTP polling")
            self._use_websocket = False
            threading.Thread(target=self._poll_track_info, daemon=True).start()

        @self._sio.on("state-update", namespace="/api/v1/realtime")
        def on_state_update(data):
            try:
                self._process_state(data)
            except Exception as e:
                logger.error(f"Error processing state update: {e}")

        @self._sio.event
        def connect():
            logger.info("WebSocket connected to ytmdesktop realtime API")

        @self._sio.event
        def disconnect():
            logger.warning("WebSocket disconnected from ytmdesktop")

        @self._sio.on("connect", namespace="/api/v1/realtime")
        def on_namespace_connect():
            logger.info("WebSocket connected to namespace /api/v1/realtime")
            # Fetch initial state via HTTP since WebSocket doesn't send current state on connect
            self._fetch_initial_state()

        @self._sio.on("disconnect", namespace="/api/v1/realtime")
        def on_namespace_disconnect():
            logger.warning("WebSocket disconnected from namespace /api/v1/realtime")

        while True:
            try:
                # Use 127.0.0.1 instead of localhost to avoid IPv6 DNS issues
                # IMPORTANT: connect to base URL, specify namespace separately
                # ytmdesktop immediately disconnects default namespace connections
                logger.info(f"Connecting to WebSocket at {self.ws_url}, namespace /api/v1/realtime")
                self._sio.connect(
                    self.ws_url,
                    transports=["websocket"],
                    auth={"token": token},
                    namespaces=["/api/v1/realtime"],
                )
                self._sio.wait()
            except Exception as e:
                logger.warning(f"WebSocket error: {e}")
                logger.info("Falling back to HTTP polling")
                self._use_websocket = False
                threading.Thread(target=self._poll_track_info, daemon=True).start()
                return

    def _fetch_initial_state(self):
        """Fetch current state via HTTP (called once on WebSocket connect)"""
        try:
            token = self._get_token()
            headers = {}
            if token:
                headers["Authorization"] = token
            response = requests.get(
                f"{self.base_url}/api/v1/state",
                headers=headers,
                timeout=5,
            )
            if response.status_code == 200:
                data = response.json()
                self._process_state(data)
            else:
                logger.warning(f"Initial state fetch failed: {response.status_code}")
        except Exception as e:
            logger.warning(f"Initial state fetch error: {e}")

    def _poll_track_info(self):
        """Poll ytmdesktop for current track info (fallback method)"""
        logger.info("Starting HTTP polling (5s interval)")
        while True:
            try:
                token = self._get_token()
                headers = {}
                if token:
                    headers["Authorization"] = token

                response = requests.get(
                    f"{self.base_url}/api/v1/state",
                    headers=headers,
                    timeout=5,
                )

                logger.debug(f"State poll status: {response.status_code}")

                if response.status_code == 200:
                    data = response.json()
                    self._process_state(data)

            except Exception as e:
                logger.debug(f"Poll error: {e}")

            time.sleep(5)  # 5 seconds - matches rate limit

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Play(self):
        logger.info("Play")
        self._playback_status = "Playing"
        self._send_command({"command": "play"})
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"PlaybackStatus": dbus.String(self._playback_status)},
            []
        )

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Pause(self):
        logger.info("Pause")
        self._playback_status = "Paused"
        self._send_command({"command": "pause"})
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"PlaybackStatus": dbus.String(self._playback_status)},
            []
        )

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def PlayPause(self):
        logger.info("PlayPause")
        if self._playback_status == "Playing":
            self._playback_status = "Paused"
            self._send_command({"command": "pause"})
        else:
            self._playback_status = "Playing"
            self._send_command({"command": "playPause"})
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"PlaybackStatus": dbus.String(self._playback_status)},
            []
        )

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Stop(self):
        logger.info("Stop")
        self._playback_status = "Stopped"
        self._send_command({"command": "pause"})
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"PlaybackStatus": dbus.String(self._playback_status)},
            []
        )

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Next(self):
        logger.info("Next")
        self._send_command({"command": "next"})
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"Metadata": self._build_metadata()},
            []
        )

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Previous(self):
        logger.info("Previous")
        self._send_command({"command": "previous"})
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"Metadata": self._build_metadata()},
            []
        )

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="d", out_signature="d")
    def Volume(self, volume: float) -> float:
        logger.info(f"Volume set to: {volume}")

        if volume < 0:
            volume = 0
        if volume > 1:
            volume = 1

        self._volume = volume
        volume_int = int(volume * 100)
        self._send_command({"command": "setVolume", "data": volume_int})

        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"Volume": dbus.Double(volume)},
            []
        )

        return volume

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="d", out_signature="d")
    def ChangeVolume(self, volume: float) -> float:
        logger.info(f"ChangeVolume: {volume}")

        new_volume = self._volume + volume
        if new_volume < 0:
            new_volume = 0
        if new_volume > 1:
            new_volume = 1

        return self.Volume(new_volume)

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="x", out_signature="")
    def Seek(self, offset: int):
        """Seek by offset in microseconds (can be negative)"""
        offset_sec = offset / 1000000
        new_position = self._position + offset_sec
        if new_position < 0:
            new_position = 0
        if self._length > 0 and new_position > self._length:
            new_position = self._length
        logger.info(f"Seek: offset={offset_sec:.1f}s, new_position={new_position:.1f}s")
        self._position = int(new_position)
        self._send_command({"command": "seekTo", "data": new_position})
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"Position": dbus.Int64(int(new_position * 1000000))},
            []
        )

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="ox", out_signature="")
    def SetPosition(self, track_id: str, position: int):
        """Set absolute position in microseconds"""
        position_sec = position / 1000000
        if position_sec < 0:
            position_sec = 0
        if self._length > 0 and position_sec > self._length:
            position_sec = self._length
        logger.info(f"SetPosition: {position_sec:.1f}s")
        self._send_command({"command": "seekTo", "data": position_sec})
        self._position = int(position_sec)
        self.PropertiesChanged(
            "org.mpris.MediaPlayer2.Player",
            {"Position": dbus.Int64(position)},
            []
        )

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Raise(self):
        logger.info("Raise")

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ssv", out_signature="")
    def Set(self, interface: str, prop: str, value):
        logger.info(f"Set {interface}.{prop} = {value}")

        if interface != "org.mpris.MediaPlayer2.Player":
            return

        if prop == "Volume":
            try:
                self.Volume(float(value))
            except (TypeError, ValueError):
                pass

        elif prop == "Shuffle":
            try:
                self._shuffle = bool(value)
                self._send_command({"command": "shuffle"})
                self.PropertiesChanged(
                    "org.mpris.MediaPlayer2.Player",
                    {"Shuffle": dbus.Boolean(self._shuffle)},
                    []
                )
            except Exception as e:
                logger.warning(f"Failed to set Shuffle: {e}")

        elif prop == "LoopStatus":
            try:
                status = str(value)
                loop_map = {"None": 0, "Playlist": 1, "Track": 2}
                if status in loop_map:
                    self._loop_status = status
                    self._send_command({"command": "repeatMode", "data": loop_map[status]})
                    self.PropertiesChanged(
                        "org.mpris.MediaPlayer2.Player",
                        {"LoopStatus": dbus.String(self._loop_status)},
                        []
                    )
            except Exception as e:
                logger.warning(f"Failed to set LoopStatus: {e}")

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, interface: str, prop: str):
        all_props = self.GetAll(interface)
        if prop in all_props:
            return all_props[prop]
        return dbus.String("")

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface: str):
        if interface == "org.mpris.MediaPlayer2.Player":
            props = {
                "PlaybackStatus": dbus.String(self._playback_status),
                "Rate": dbus.Double(1.0),
                "MinimumRate": dbus.Double(1.0),
                "MaximumRate": dbus.Double(1.0),
                "CanPlay": dbus.Boolean(True),
                "CanPause": dbus.Boolean(True),
                "CanStop": dbus.Boolean(True),
                "CanGoNext": dbus.Boolean(True),
                "CanGoPrevious": dbus.Boolean(True),
                "CanSeek": dbus.Boolean(True),
                "CanChangeVolume": dbus.Boolean(True),
                "CanControl": dbus.Boolean(True),
                "Shuffle": dbus.Boolean(self._shuffle),
                "LoopStatus": dbus.String(self._loop_status),
                "Volume": dbus.Double(self._volume),
                "Position": dbus.Int64(self._position * 1000000),
                "Metadata": dbus.Dictionary(self._build_metadata(), signature="sv"),
            }
            return dbus.Dictionary(props, signature="sv")
        elif interface == "org.mpris.MediaPlayer2":
            props = {
                "Identity": dbus.String("YTMDesktop MPRIS Bridge"),
                "DesktopEntry": dbus.String("youtube-music-desktop-app"),
                "SupportedUriSchemes": dbus.Array(["https"], signature="s"),
                "SupportedMimeTypes": dbus.Array([], signature="s"),
            }
            return dbus.Dictionary(props, signature="sv")
        return dbus.Dictionary(signature="sv")

    @dbus.service.signal("org.freedesktop.DBus.Properties", signature="sa{sv}as")
    def PropertiesChanged(self, interface: str, changed: dict, invalidated: list):
        pass

    def _send_command(self, command: dict):
        # Get fresh token before each command
        token = self._get_token()

        headers = {}
        if token:
            headers["Authorization"] = token

        try:
            response = requests.post(
                f"{self.base_url}/api/v1/command",
                json=command,
                headers=headers,
                timeout=3,
            )
            if response.status_code == 204:
                logger.info(f"Command sent: {command}")
            else:
                logger.warning(f"Command failed: {response.status_code} - {response.text}")
        except requests.exceptions.ConnectionError:
            logger.warning("Cannot connect to ytmdesktop")
        except requests.exceptions.Timeout:
            logger.warning("Timeout connecting to ytmdesktop")
        except Exception as e:
            logger.error(f"Error: {e}")


def main():
    parser = argparse.ArgumentParser(description="MPRIS bridge for YouTube Music Desktop App")
    parser.add_argument("--port", type=int, default=DEFAULT_COMPANION_PORT, help="Companion Server port")
    parser.add_argument("--service-name", default=MPRIS_SERVICE_NAME, help="MPRIS service name")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    parser.add_argument("--poll", action="store_true", help="Use HTTP polling instead of WebSocket")
    args = parser.parse_args()

    if args.verbose:
        logger.setLevel(logging.DEBUG)

    logger.info(f"Starting MPRIS bridge (port={args.port}, service={args.service_name})")
    logger.info(f"App: '{APP_NAME}' (id: '{APP_ID}', v{APP_VERSION})")

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()

    try:
        bus_name = dbus.service.BusName(args.service_name, bus)
        logger.info(f"Bus name '{args.service_name}' registered")
    except dbus.exceptions.NameExistsException:
        logger.error(f"Service {args.service_name} already exists!")
        sys.exit(1)

    mainloop = GLib.MainLoop()

    player = MPRISPlayer(bus_name, args.port, mainloop=mainloop)

    # Force polling mode if requested
    if args.poll:
        player._use_websocket = False
        threading.Thread(target=player._poll_track_info, daemon=True).start()

    logger.info("MPRIS player object created")
    logger.info("MPRIS bridge started!")
    logger.info(f"Use 'playerctl --player=ytmdesktop_mpris status' to test")

    def signal_handler(sig, frame):
        logger.info("Shutting down...")
        if player._sio:
            try:
                player._sio.disconnect()
            except Exception:
                pass
        mainloop.quit()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        mainloop.run()
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt received, shutting down")
    except Exception as e:
        logger.error(f"Mainloop error: {e}")

    logger.info("Goodbye!")


if __name__ == "__main__":
    main()
