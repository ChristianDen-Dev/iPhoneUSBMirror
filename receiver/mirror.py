"""
mirror.py - Den-Dev Live receiver (Windows). Run this file.

Shows the iPhone screen (sent over the USB cable by the iPhone app's
broadcast) in a window called "Den-Dev Live" and plays the game sound.

Three window modes:
  Normal      : proper window with a toolbar (buttons), live status bar and
                a step-by-step "how to connect" screen.
  Stream Mode : (F2) clean picture only, at the iPhone's exact pixel size
                (1:1, sharpest). Capture THIS in OBS / TikTok LIVE Studio.
                Right-click opens a Windows menu that never shows in the capture.
  Fullscreen  : (F11 or double-click) controls appear when the mouse moves.

Keys: F2 Stream Mode | F11 fullscreen | Esc back | F12 screenshot | F9 record
      M mute | Up/Down or mouse wheel volume | T always on top | R flip
      S sharpen | F1 statistics | O open recordings folder | H help

Debug: --tcp 127.0.0.1:2345 connects to a plain TCP address instead of usbmux
       (used with tools\\fake_iphone.py for testing without the phone).
"""

import argparse
import collections
import json
import math
import os
import time

import pygame

import ui
import winutil
from audio_player import AudioRouter
from core import ST_CONNECTED, ST_NO_APP, ST_NO_USB, Receiver, Shared
from recorder import Recorder
from ui import (ACCENT, AMBER, BG, DIM, FAINT, GREEN, HEAT_COLORS, HOVER, LINE, ON, PANEL,
                PANEL_2, PRESSED, RED, TEXT)

VERSION = "1.0"
WINDOW_TITLE = "Den-Dev Live"
APP_FOLDER = "iPhone USB Mirror"
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")

DEFAULTS = {
    "flip_landscape": False,
    "sharpen": True,
    "stream_mode": False,
    "stream_hide_titlebar": False,   # Stream Mode without a title bar (old behaviour)
    "always_on_top": False,
    "show_stats": False,
    "volume": 100,                   # laptop volume 0-150 % (the stream always gets 100 %)
    "stream_output": True,           # send game sound to the VB-Audio cable for TikTok / OBS
    "mic_source": "off",             # ONE mic into the stream: "off" (= OBS / TikTok mic, best) / "auto" / "laptop" / "phone"
    "mic_v2": False,                 # one-time switch of old setups to "off" (done once, then True)
    "mic_gain": 100,                 # mic loudness in the stream, %
    "window_w": 1280,
    "window_h": 800,
    "link_mode": "auto",             # connection: "auto" (USB first, then Wi-Fi) / "usb" / "wifi"
    "wifi_hosts": [],                # iPhone Wi-Fi IPs that worked before
    "android_hosts": [],             # Android phones switched to Wi-Fi before
    "android_keep_sound": False,     # Android 13+: game sound also stays on the phone
}

HELP_ROWS = [
    ("F2", "Stream Mode: clean 1:1 picture for OBS / TikTok LIVE Studio"),
    ("F11 / double-click", "Fullscreen"),
    ("Esc", "Leave fullscreen / Stream Mode / this help"),
    ("F12", "Screenshot  (Pictures \\ iPhone USB Mirror)"),
    ("F9", "Start / stop recording  (Videos \\ iPhone USB Mirror)"),
    ("M", "Laptop sound on/off (the stream keeps its sound via VB-Cable)"),
    ("Up / Down, wheel", "Laptop volume"),
    ("A", "Sound panel: where game sound and mic come from"),
    ("V", "Stream mic: Auto \u2192 Laptop \u2192 Phone \u2192 Off (only one at a time)"),
    ("N", "Mute / unmute the stream mic"),
    ("T", "Always on top"),
    ("R", "Flip landscape 180°"),
    ("S", "Sharpen when the picture is enlarged"),
    ("F1", "Statistics"),
    ("O", "Open recordings folder"),
    ("L", "Connection: Auto \u2192 USB only \u2192 Wi-Fi only"),
    ("W", "Find the phone on Wi-Fi now"),
    ("Click / drag", "Android: tap / swipe on the phone"),
    ("Backspace / Home / End", "Android: Back / Home / Recent apps"),
    ("Right-click", "All options"),
]


LINK_MODES = ("auto", "usb", "wifi")
LINK_LABEL = {"auto": "Auto (USB first, then Wi-Fi)", "usb": "USB cable only", "wifi": "Wi-Fi only"}
LINK_ICON = {"auto": "linkauto", "usb": "usb", "wifi": "wifi"}

MIC_SOURCES = ("auto", "laptop", "phone", "off")
MIC_LABEL = {"auto": "Auto mic", "laptop": "Laptop mic", "phone": "Phone mic", "off": "No mic (TikTok/OBS mic)"}


def load_settings():
    cfg = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if k in cfg and type(v) is type(cfg[k]):
                cfg[k] = v
    except (OSError, ValueError):
        pass
    if not cfg["mic_v2"]:
        # Most people use the mic in OBS / TikTok LIVE Studio. A second mic from this app
        # puts the voice in the stream twice (echo, "interrupting" sounds). Start with
        # no mic once; V still switches the app's mic on for people who want it.
        cfg["mic_source"] = "off"
        cfg["mic_v2"] = True
    return cfg


def fix_default_speaker():
    """If Windows made the virtual cable the default speaker (VB-Cable's
    installer does that), switch the default back to the real speakers -
    otherwise every other laptop sound would go nowhere."""
    try:
        from audio_player import wasapi_outputs
        devs, default = wasapi_outputs()
        names = dict(devs)
        if "CABLE" not in names.get(default, ""):
            return
        real = next((n for _, n in devs if "CABLE" not in n and "VB-Audio" not in n), None)
        if not real:
            return
        import subprocess
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools", "set_default_speaker.ps1")
        match = real.split("(")[-1].split(")")[0] if "(" in real else real    # e.g. "Realtek(R) Audio"
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, match],
                           capture_output=True, text=True, timeout=20, creationflags=0x08000000)
        print(f"[audio] Windows default speaker was the cable -> {r.stdout.strip().splitlines()[-1:]}", flush=True)
        import sounddevice as sd
        sd._terminate()          # re-read the device list (new default)
        sd._initialize()
    except Exception as e:
        print(f"[audio] could not fix the default speaker: {e}", flush=True)


def fmt_time(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


class App:
    def __init__(self, tcp_address):
        winutil.set_dpi_aware()
        self.cfg = load_settings()

        s = self.s = Shared()
        s.flip_landscape = self.cfg["flip_landscape"]
        s.sharpen = self.cfg["sharpen"]
        if self.cfg["link_mode"] not in LINK_MODES:
            self.cfg["link_mode"] = "auto"
        s.link_mode = self.cfg["link_mode"]
        s.wifi_hosts = list(self.cfg["wifi_hosts"])
        s.android_hosts = list(self.cfg["android_hosts"])
        s.android_keep_sound = self.cfg["android_keep_sound"]
        fix_default_speaker()
        self.router = s.audio = AudioRouter(self.cfg["stream_output"])
        self.audio = self.router.laptop          # what you hear on the laptop
        if self.cfg["mic_source"] not in MIC_SOURCES:
            self.cfg["mic_source"] = "off"
        self.router.stream.mix_gain = self.cfg["mic_gain"] / 100
        self.router.set_mic_source(self.cfg["mic_source"])
        self.audio.set_volume(self.cfg["volume"] / 100)
        print(f"[audio] stream output: {self.router.cable_name or 'VB-Audio cable not found'}"
              f"{'' if self.cfg['stream_output'] else ' (switched off)'}", flush=True)
        self.rec = s.recorder = Recorder()
        self.rec.on_finished = self._recording_finished

        pygame.init()
        pygame.display.set_caption(WINDOW_TITLE)
        pygame.display.set_icon(ui.make_window_icon())
        self.p = ui.Painter(winutil.ui_scale())
        self.desktop = pygame.display.get_desktop_sizes()[0]

        self.fullscreen = False
        self.stream_mode = self.cfg["stream_mode"]
        self.windowed_size = (self.cfg["window_w"], self.cfg["window_h"])
        self.normal_pos = None
        self.stream_size = None
        self.screen = None
        self.set_window()

        # UI state
        self.buttons = []                # [(key, rect, tooltip)] from the last draw
        self.slider_rect = None
        self.meter_rect = None
        self.hover, self.hover_since, self.tip_shown = None, 0.0, False
        self.pressed = None
        self.dragging = False
        self.show_help = False
        self.show_sound = False
        self.last_mouse = time.monotonic()
        self.cursor_visible = True
        self.overlay_visible = False     # fullscreen toolbar
        self.last_click = (0.0, (0, 0))
        self.video_rect = None           # where the picture is drawn (for Android touches)
        self.touching = False            # left button held on an Android picture
        self.toasts = []                 # [(text, color, start)]
        self.messages = collections.deque()   # toasts from other threads
        self.current = None              # (surface, numpy array kept alive)
        self.last_seq = -1
        self.dirty = True
        self.last_sig = None
        # stats
        self.fps = 0.0
        self.mbps = 0.0
        self._tick_t = time.perf_counter()
        self._tick_frames = 0
        self._tick_bytes = 0
        self._shown = 0
        self._log_tick = 0
        self._anim_at = 0.0

        self.receiver = Receiver(s, tcp_address)
        self.receiver.start()

    # ================================================================ window
    @property
    def mode(self):
        return "full" if self.fullscreen else ("stream" if self.stream_mode else "normal")

    @property
    def live(self):
        return self.current is not None and self.s.state == ST_CONNECTED

    def hwnd(self):
        return winutil.get_hwnd()

    def stream_window_size(self):
        vw, vh = self.s.video_size
        if vw <= 0 or vh <= 0:
            vw, vh = 1918, 886                       # landscape iPhone until the first frame
        wa = winutil.work_area() or (0, 0, *self.desktop)
        ew, eh = (0, 0) if self.cfg["stream_hide_titlebar"] else winutil.frame_extra(self.hwnd())
        avail_w = wa[2] - wa[0] - ew
        avail_h = wa[3] - wa[1] - eh
        scale = min(1.0, avail_w / vw, avail_h / vh)
        return (max(2, int(vw * scale) & ~1), max(2, int(vh * scale) & ~1))

    def set_window(self):
        mode = self.mode
        if mode == "full":
            self.screen = pygame.display.set_mode(self.desktop, pygame.NOFRAME)
            winutil.move_window(self.hwnd(), 0, 0)
        elif mode == "stream":
            size = self.stream_window_size()
            flags = pygame.NOFRAME if self.cfg["stream_hide_titlebar"] else 0
            self.screen = pygame.display.set_mode(size, flags)
            self.stream_size = size
        else:
            self.screen = pygame.display.set_mode(self.windowed_size, pygame.RESIZABLE)
        hwnd = self.hwnd()
        winutil.dark_title_bar(hwnd)
        winutil.set_topmost(hwnd, self.cfg["always_on_top"])
        if mode != "full":
            winutil.keep_on_screen(hwnd)
        self.dirty = True

    def remember_normal_pos(self):
        if self.mode == "normal":
            self.windowed_size = self.screen.get_size()
            r = winutil.window_rect(self.hwnd())
            self.normal_pos = r[:2] if r else None

    def restore_normal_pos(self):
        if self.mode == "normal" and self.normal_pos:
            winutil.move_window(self.hwnd(), *self.normal_pos)
            winutil.keep_on_screen(self.hwnd())

    def save(self):
        self.cfg["flip_landscape"] = self.s.flip_landscape
        self.cfg["sharpen"] = self.s.sharpen
        self.cfg["stream_mode"] = self.stream_mode
        self.cfg["window_w"], self.cfg["window_h"] = self.windowed_size
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=1)
        except OSError:
            pass

    # ================================================================ actions
    def toast(self, text, color=TEXT, force=False):
        print(f"[ui] {text}", flush=True)
        if self.mode != "stream" or force:          # keep the stream picture clean
            self.toasts = [(text, color, time.monotonic())]
            self.dirty = True

    def do(self, key):
        s = self.s
        if key == "stream":
            self.remember_normal_pos()
            self.fullscreen = False
            self.stream_mode = not self.stream_mode
            self.set_window()
            self.restore_normal_pos()
            self.save()
            if self.stream_mode:
                self.toast("Stream Mode  ·  Esc or F2 to exit  ·  right-click for options", force=True)
        elif key == "full":
            if not self.fullscreen:
                self.remember_normal_pos()
            self.fullscreen = not self.fullscreen
            self.set_window()
            self.restore_normal_pos()
        elif key == "shot":
            if not self.live:
                self.toast("No picture yet - start the broadcast first", AMBER)
            else:
                name = time.strftime("Screenshot %Y-%m-%d %H-%M-%S.png")
                path = os.path.join(winutil.known_folder(winutil.FOLDER_PICTURES, "Pictures"), APP_FOLDER, name)
                s.snapshot_request = (path, self._screenshot_done)
        elif key == "rec":
            if self.rec.active:
                self.rec.stop()
                self.toast("Saving recording...", DIM)
            elif not self.live:
                self.toast("No picture yet - start the broadcast first", AMBER)
            else:
                name = time.strftime("Recording %Y-%m-%d %H-%M-%S.mp4")
                path = os.path.join(winutil.known_folder(winutil.FOLDER_VIDEOS, "Videos"), APP_FOLDER, name)
                self.rec.start(path)
                self.toast("Recording started  (F9 to stop)", RED)
        elif key == "folder":
            winutil.open_folder(os.path.join(winutil.known_folder(winutil.FOLDER_VIDEOS, "Videos"), APP_FOLDER))
        elif key == "flip":
            s.flip_landscape = not s.flip_landscape
            self.save()
            self.toast(f"Landscape flip {'on' if s.flip_landscape else 'off'}")
        elif key == "sharpen":
            s.sharpen = not s.sharpen
            self.save()
            self.toast(f"Sharpen {'on' if s.sharpen else 'off'}")
        elif key == "pin":
            self.cfg["always_on_top"] = not self.cfg["always_on_top"]
            winutil.set_topmost(self.hwnd(), self.cfg["always_on_top"])
            self.save()
            self.toast(f"Always on top {'on' if self.cfg['always_on_top'] else 'off'}")
        elif key == "mute":
            muted = self.audio.toggle_mute()
            if not muted:
                self.toast("Laptop sound on")
            elif self.router.cable_ok:
                self.toast("Laptop sound off  -  the stream still has the game sound", GREEN)
            else:
                self.toast("Sound off - this also mutes the stream (VB-Cable output is off)", AMBER)
        elif key == "micmute":
            if self.router.mic_source == "off":
                self.toast("No mic selected - press V to choose Laptop or Phone mic", AMBER)
            else:
                self.router.mic_muted = not self.router.mic_muted
                if self.router.mic_muted:
                    self.router.stream.reset_mix()     # drop mic sound still waiting
                name = MIC_LABEL[self.router.mic_source]
                self.toast(f"{name} MUTED" if self.router.mic_muted else f"{name} on",
                           RED if self.router.mic_muted else GREEN, force=True)
        elif key in ("micsrc", "mic_auto", "mic_laptop", "mic_phone", "mic_off"):
            if not self.router.cable_ok:
                self.toast("Needs the VB-Audio cable output (right-click \u2192 Send game sound to stream)", AMBER)
            else:
                if key == "micsrc":
                    src = MIC_SOURCES[(MIC_SOURCES.index(self.router.mic_source) + 1) % len(MIC_SOURCES)]
                else:
                    src = key[4:]
                self.cfg["mic_source"] = src
                self.router.set_mic_source(src)
                self.router.mic_muted = False
                self.save()
                msg = "Stream mic: " + MIC_LABEL[src]
                if src == "auto":
                    msg += "  (phone mic; laptop mic when the phone mic is silent)"
                elif src == "phone" and not self.router.mic_active:
                    msg += "  -  " + self.phone_mic_help()
                elif src == "laptop" and not self.router.mic_ready:
                    msg += f"  -  cannot open it ({self.router.laptop_mic.error})"
                self.toast(msg, GREEN if self.router.mic_ready or src == "off" else AMBER, force=True)
        elif key in ("mic+", "mic-"):
            self.cfg["mic_gain"] = int(min(300, max(0, self.cfg["mic_gain"] + (25 if key == "mic+" else -25))))
            self.router.stream.mix_gain = self.cfg["mic_gain"] / 100
            self.save()
            self.toast(f"Mic loudness {self.cfg['mic_gain']} %")
        elif key == "sound":
            self.show_sound = not self.show_sound
            self.show_help = False
        elif key == "cable":
            if not self.router.cable_name:
                self.toast("VB-Audio Virtual Cable is not installed", AMBER)
            else:
                self.cfg["stream_output"] = not self.cfg["stream_output"]
                self.router.set_stream_enabled(self.cfg["stream_output"])
                self.save()
                self.toast("Game sound to stream cable: " + ("ON" if self.cfg["stream_output"] else "OFF"))
        elif key in ("vol+", "vol-"):
            self.set_volume(self.cfg["volume"] + (10 if key == "vol+" else -10))
        elif key == "stats":
            self.cfg["show_stats"] = not self.cfg["show_stats"]
            self.save()
        elif key == "help":
            self.show_help = not self.show_help
            self.show_sound = False
        elif key == "hidetitle":
            self.cfg["stream_hide_titlebar"] = not self.cfg["stream_hide_titlebar"]
            self.save()
            if self.mode == "stream":
                self.set_window()
        elif key in ("aback", "ahome", "aapps"):
            ctl = s.control
            if ctl is None:
                self.toast("Only for Android phones", AMBER)
            else:
                import android
                ctl.key({"aback": android.KEY_BACK, "ahome": android.KEY_HOME,
                         "aapps": android.KEY_APP_SWITCH}[key])
        elif key in ("link", "link_auto", "link_usb", "link_wifi"):
            mode = (LINK_MODES[(LINK_MODES.index(s.link_mode) + 1) % len(LINK_MODES)] if key == "link"
                    else key[5:])
            self.cfg["link_mode"] = mode
            self.receiver.set_link_mode(mode)
            self.save()
            tip = {"auto": "uses the cable when plugged in, otherwise Wi-Fi",
                   "usb": "lowest delay - Wi-Fi is not used",
                   "wifi": "no cable - same Wi-Fi or the phone's hotspot"}[mode]
            self.toast(f"Connection: {LINK_LABEL[mode]}  -  {tip}", ACCENT, force=True)
        elif key == "wifi_scan":
            if s.link_mode == "usb":
                self.do("link_auto")
            self.receiver.wifi.scan_now.set()
            self.toast("Looking for the phone on Wi-Fi...  (start mirroring in the Den-Dev Live app)", ACCENT)
        elif key == "android_wifi":
            self.receiver.android_to_wifi()
        elif key == "android_sound":
            s.android_keep_sound = self.cfg["android_keep_sound"] = not s.android_keep_sound
            self.save()
            self.toast("Android sound: " + ("laptop + phone (Android 13+)" if s.android_keep_sound
                                            else "laptop only (phone speaker silent)"))
            self.receiver.android_restart()
        elif key == "forget":
            s.wifi_hosts, s.android_hosts = [], []
            self.cfg["wifi_hosts"], self.cfg["android_hosts"] = [], []
            self.save()
            self.toast("Saved Wi-Fi phones forgotten")
        elif key == "menu":
            self.show_menu()
        elif key == "quit":
            s.running = False
        self.dirty = True

    def set_volume(self, v):
        v = int(min(150, max(0, v)))
        self.cfg["volume"] = v
        self.audio.set_volume(v / 100)
        if self.audio.muted and v > 0:
            self.audio.toggle_mute()
        self.dirty = True

    def show_menu(self):
        rec = self.rec.active
        items = [
            ("stream", "Stream Mode (clean picture for OBS / TikTok)\tF2", self.stream_mode, True),
            ("full", "Fullscreen\tF11", self.fullscreen, True),
            None,
            ("shot", "Take screenshot\tF12", False, self.live),
            ("rec", ("Stop recording" if rec else "Start recording") + "\tF9", rec, rec or self.live),
            ("folder", "Open recordings folder\tO", False, True),
            None,
            ("sound", "Sound panel (game sound / mic)\tA", self.show_sound, True),
            ("cable", "Send game sound to stream (VB-Cable)", self.router.cable_ok, bool(self.router.cable_name)),
            ("mute", "Laptop sound off\tM", self.audio.muted, True),
            None,
            ("mic_auto", "Stream mic: Auto (phone, else laptop)\tV", self.router.mic_source == "auto", self.router.cable_ok),
            ("mic_laptop", "Stream mic: Laptop / headset mic", self.router.mic_source == "laptop", self.router.cable_ok),
            ("mic_phone", "Stream mic: Phone mic", self.router.mic_source == "phone", self.router.cable_ok),
            ("mic_off", "Stream mic: none (use TikTok / OBS mic)", self.router.mic_source == "off", self.router.cable_ok),
            ("micmute", "Mute stream mic\tN", self.router.mic_muted, self.router.mic_source != "off"),
            ("mic+", f"Mic louder  ({self.cfg['mic_gain']} %)", False, self.cfg["mic_gain"] < 300),
            ("mic-", "Mic quieter", False, self.cfg["mic_gain"] > 0),
            ("vol+", f"Laptop volume up  ({self.cfg['volume']} %)\tUp", False, self.cfg["volume"] < 150),
            ("vol-", "Laptop volume down\tDown", False, self.cfg["volume"] > 0),
            None,
            ("wifi_scan", "Find phone on Wi-Fi now\tW", False, True),
            ("link_auto", "Connection: Auto (USB first, then Wi-Fi)\tL", self.s.link_mode == "auto", True),
            ("link_usb", "Connection: USB cable only", self.s.link_mode == "usb", True),
            ("link_wifi", "Connection: Wi-Fi only", self.s.link_mode == "wifi", True),
            ("android_wifi", "Android: switch to Wi-Fi (then unplug the cable)", False,
             self.s.device_kind == "Android" and self.s.link_name == "USB"),
            ("android_sound", "Android: keep game sound on the phone too (Android 13+)",
             self.s.android_keep_sound, True),
            ("forget", "Forget saved Wi-Fi phones", False, bool(self.s.wifi_hosts or self.s.android_hosts)),
            None,
            ("pin", "Always on top\tT", self.cfg["always_on_top"], True),
            ("flip", "Flip landscape 180°\tR", self.s.flip_landscape, True),
            ("sharpen", "Sharpen when enlarged\tS", self.s.sharpen, True),
            ("hidetitle", "Stream Mode: hide title bar", self.cfg["stream_hide_titlebar"], True),
            ("stats", "Show statistics\tF1", self.cfg["show_stats"], True),
            None,
            ("help", "Keyboard shortcuts\tH", self.show_help, True),
            ("quit", "Exit\tAlt+F4", False, True),
        ]
        self.pressed, self.dragging = None, False
        key = winutil.popup_menu(self.hwnd(), items)
        if key:
            self.do(key)
        self.dirty = True

    def _screenshot_done(self, path, error):
        self.messages.append((f"Screenshot saved: {os.path.basename(path)}", GREEN) if not error
                             else (f"Screenshot failed: {error}", RED))

    def _recording_finished(self, path, error):
        if error:
            self.messages.append((f"Recording problem: {error}", RED))
        else:
            self.messages.append((f"Recording saved: {os.path.basename(path)}  (O opens the folder)", GREEN))

    # ================================================================ input
    KEYS = {
        pygame.K_F2: "stream", pygame.K_F11: "full", pygame.K_F12: "shot", pygame.K_F9: "rec",
        pygame.K_m: "mute", pygame.K_UP: "vol+", pygame.K_DOWN: "vol-", pygame.K_EQUALS: "vol+",
        pygame.K_PLUS: "vol+", pygame.K_KP_PLUS: "vol+", pygame.K_MINUS: "vol-", pygame.K_KP_MINUS: "vol-",
        pygame.K_t: "pin", pygame.K_r: "flip", pygame.K_s: "sharpen", pygame.K_F1: "stats",
        pygame.K_o: "folder", pygame.K_h: "help", pygame.K_a: "sound", pygame.K_n: "micmute", pygame.K_v: "micsrc",
        pygame.K_w: "wifi_scan", pygame.K_l: "link", pygame.K_BACKSPACE: "aback", pygame.K_HOME: "ahome", pygame.K_END: "aapps",
    }

    def phone_mic_help(self):
        """How to switch the phone mic on, for the phone that is connected."""
        kind = self.s.device_kind
        if kind == "Android app":
            return "turn ON 'Your mic to the stream' in the Den-Dev Live app (or the bubble / notification)"
        if kind == "Android":
            return "tap Start mirroring in the Den-Dev Live app on the phone (adds your mic)"
        return "stop the broadcast, tap Microphone ON in the Start Broadcast sheet, start again"

    def touch(self, action, pos):
        """Window position -> finger on the Android phone."""
        ctl, r = self.s.control, self.video_rect
        if ctl is None or r is None or not ctl.screen[0]:
            return False
        w, h = ctl.screen
        ctl.touch(action, (pos[0] - r.left) * w / max(1, r.width), (pos[1] - r.top) * h / max(1, r.height))
        return True

    def on_video(self, pos):
        return self.s.control is not None and self.video_rect is not None and self.video_rect.collidepoint(pos)

    def hit(self, pos):
        if self.slider_rect and self.slider_rect.collidepoint(pos):
            return "slider"
        if self.meter_rect and self.meter_rect.collidepoint(pos):
            return "sound"
        for key, rect, _ in self.buttons:
            if rect.collidepoint(pos):
                return key
        return None

    def slider_set(self, x):
        r = self.slider_rect
        frac = (x - r.left - self.p.px(6)) / max(1, r.width - self.p.px(12))
        self.set_volume(round(min(1.0, max(0.0, frac)) * 150 / 5) * 5)

    def handle_events(self):
        now = time.monotonic()
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.s.running = False
            elif e.type in (pygame.VIDEORESIZE, pygame.WINDOWSIZECHANGED):
                self.screen = pygame.display.get_surface()
                if self.mode == "normal":
                    self.windowed_size = self.screen.get_size()
                self.dirty = True
            elif e.type in (pygame.WINDOWEXPOSED, pygame.WINDOWFOCUSGAINED, pygame.WINDOWRESTORED):
                self.dirty = True
            elif e.type == pygame.MOUSEMOTION:
                self.last_mouse = now
                if not self.cursor_visible:
                    pygame.mouse.set_visible(True)
                    self.cursor_visible = True
                if self.dragging:
                    self.slider_set(e.pos[0])
                if self.touching:
                    import android
                    self.touch(android.TOUCH_MOVE, e.pos)
                h = self.hit(e.pos)
                if h != self.hover:
                    self.hover, self.hover_since, self.tip_shown = h, now, False
                    self.dirty = True
            elif e.type in (pygame.WINDOWLEAVE, pygame.WINDOWFOCUSLOST) and self.touching:
                import android
                self.touch(android.TOUCH_UP, pygame.mouse.get_pos())
                self.touching = False
            elif e.type == pygame.WINDOWLEAVE:
                if self.hover:
                    self.hover = None
                    self.dirty = True
            elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                h = self.hit(e.pos)
                if h == "slider":
                    self.dragging = True
                    self.slider_set(e.pos[0])
                elif h:
                    self.pressed = h
                    self.dirty = True
                elif self.on_video(e.pos):                 # Android: the mouse is a finger
                    import android
                    self.touching = self.touch(android.TOUCH_DOWN, e.pos)
                elif self.mode != "stream":
                    t, p = self.last_click
                    if now - t < 0.35 and abs(e.pos[0] - p[0]) < 8 and abs(e.pos[1] - p[1]) < 8:
                        self.do("full")
                        self.last_click = (0.0, (0, 0))
                    else:
                        self.last_click = (now, e.pos)
            elif e.type == pygame.MOUSEBUTTONUP and e.button == 1:
                if self.touching:
                    import android
                    self.touch(android.TOUCH_UP, e.pos)
                    self.touching = False
                elif self.dragging:
                    self.dragging = False
                    self.save()
                elif self.pressed:
                    key, self.pressed = self.pressed, None
                    if self.hit(e.pos) == key:
                        self.do(key)
                    self.dirty = True
            elif e.type == pygame.MOUSEBUTTONUP and e.button == 3:
                self.show_menu()
            elif e.type == pygame.MOUSEWHEEL:
                self.set_volume(self.cfg["volume"] + 5 * (1 if e.y > 0 else -1))
                self.toast(f"Volume {self.cfg['volume']} %")
                self.save()
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_ESCAPE:
                    if self.show_help or self.show_sound:
                        self.show_help = self.show_sound = False
                    elif self.fullscreen:
                        self.do("full")
                    elif self.stream_mode:
                        self.do("stream")
                    self.dirty = True
                elif e.key in self.KEYS:
                    key = self.KEYS[e.key]
                    self.do(key)
                    if key in ("vol+", "vol-"):
                        self.toast(f"Volume {self.cfg['volume']} %")
                        self.save()

        # cursor + fullscreen toolbar auto-hide (never in normal mode)
        idle = now - self.last_mouse
        if self.mode != "normal" and idle > 2.0 and self.cursor_visible and not self.dragging:
            pygame.mouse.set_visible(False)
            self.cursor_visible = False
        overlay = self.mode == "full" and (idle < 2.5 or self.dragging)
        if overlay != self.overlay_visible:
            self.overlay_visible = overlay
            self.dirty = True
        if self.hover and not self.tip_shown and now - self.hover_since > 0.5:
            self.dirty = True

    # ================================================================ drawing
    def layout(self):
        w, h = self.screen.get_size()
        if self.mode == "normal":
            tb, sb = self.p.px(58), self.p.px(30)
            return (pygame.Rect(0, 0, w, tb), pygame.Rect(0, tb, w, max(2, h - tb - sb)),
                    pygame.Rect(0, h - sb, w, sb))
        toolbar = pygame.Rect(0, 0, w, self.p.px(58)) if self.overlay_visible else None
        return toolbar, pygame.Rect(0, 0, w, h), None

    def status_pill(self):
        st = self.s.state
        if self.live:
            vw, vh = self.s.video_size
            return f"Live  {vw}×{vh}  {self.fps:.0f} fps", GREEN
        if st == ST_CONNECTED:
            return "Connected - waiting for picture", ACCENT
        if st == ST_NO_APP:
            return {"iphone": ("iPhone found - start the broadcast", ACCENT),
                    "iphone_wifi": (f"iPhone seen on Wi-Fi ({self.s.hint}) - broadcast not answering", AMBER),
                    "android_unauth": ("Android found - tap Allow on the phone", AMBER),
                    "android_error": ("Android found - could not start", RED)}.get(
                        self.s.found, ("Phone found", ACCENT))
        return {"auto": "Waiting for a phone (USB or Wi-Fi)", "usb": "Waiting for a phone (USB cable)",
                "wifi": "Waiting for a phone (Wi-Fi)"}[self.s.link_mode], AMBER

    def toolbar_specs(self):
        a, s, c = self.audio, self.s, self.cfg
        rec = self.rec.active
        return [
            ("link", LINK_ICON[s.link_mode],
             f"Connection: {LINK_LABEL[s.link_mode]}  -  click / L to switch"
             + (f"  (now: {s.link_name})" if s.link_name else ""), True, None),
            "sep",
            ("stream", "stream", "Stream Mode: clean picture for OBS / TikTok (F2)", self.stream_mode, None),
            ("full", "unfull" if self.fullscreen else "full", "Fullscreen (F11)", self.fullscreen, None),
            "sep",
        ] + ([
            ("aback", "back", "Android: Back (Backspace)", False, None),
            ("ahome", "home", "Android: Home (Home key)", False, None),
            ("aapps", "apps", "Android: Recent apps (End key)", False, None),
            "sep",
        ] if s.control is not None else []) + [
            ("shot", "shot", "Screenshot (F12)", False, None),
            ("rec", "stop" if rec else "rec", "Stop recording (F9)" if rec else "Record video (F9)", rec, RED),
            "sep",
            ("flip", "flip", "Flip landscape 180° (R)", s.flip_landscape, None),
            ("sharpen", "HD", "Sharpen when enlarged (S)", s.sharpen, None),
            ("pin", "pin" if not c["always_on_top"] else "unpin", "Always on top (T)", c["always_on_top"], None),
            "sep",
            "meter",
            ("micsrc", "micoff" if self.router.mic_muted or self.router.mic_source == "off" else "mic",
             f"Stream mic: {MIC_LABEL[self.router.mic_source]}"
             f"{' (' + self.router.effective_mic + ')' if self.router.mic_source == 'auto' else ''}"
             "  -  click / V to switch, N to mute",
             self.router.mic_source != "off",
             RED if self.router.mic_muted else (AMBER if self.router.mic_source != "off" and not self.router.mic_ready
                                                else None)),
            ("mute", "mute" if a.muted else "vol", "Laptop sound on/off - stream keeps sound (M)", a.muted, None),
            "slider",
            "sep",
            ("stats", "stats", "Statistics (F1)", c["show_stats"], None),
            ("folder", "folder", "Open recordings folder (O)", False, None),
            ("help", "help", "Keyboard shortcuts (H)", self.show_help, None),
            ("menu", "menu", "All options (or right-click)", False, None),
        ]

    def draw_toolbar(self, rect):
        """Top bar: logo + status on the left, a row of 3D keys on the right."""
        p, scr, s = self.p, self.screen, self.s
        px = p.px
        scr.blit(p.gradient(rect.size, ((24, 26, 48), (12, 13, 26))), rect.topleft)
        wifi = "wi" in (s.link_name or "").lower()
        accent = ui.G_LIVE if self.live else (ui.G_WIFI if wifi else ui.G_USB)
        p.grad_rect(scr, pygame.Rect(rect.left, rect.bottom - px(2), rect.width, px(2)), accent, horizontal=True)
        cy = rect.centery - px(1)
        bw, bh, gap, sep, sl_w, mt_w = px(40), px(38), px(5), px(16), px(124), px(40)
        specs = self.toolbar_specs()
        total = sum(sep if x == "sep" else sl_w if x == "slider" else (mt_w + gap) if x == "meter" else bw + gap
                    for x in specs)
        x = rect.right - total - px(10)

        # left: logo + name + status (only what fits)
        lx = px(14)
        logo = self._logo(px(28))
        title = p.gradient_text(p.f_h2_b, WINDOW_TITLE, ((255, 255, 255), (178, 168, 255)))
        label, color = self.status_pill()
        live = self.live
        pill_w = p.f_small_b.size(label)[0] + px(44)
        badge_w = px(52) if live else 0
        if lx + logo.get_width() + px(10) + title.get_width() + px(16) < x:
            p.blit_glow(scr, (lx + logo.get_width() // 2, cy), ui.G_USB[1], logo.get_width() * 0.6, 60)
            scr.blit(logo, (lx, cy - logo.get_height() // 2))
            lx += logo.get_width() + px(10)
            scr.blit(title, (lx, cy - title.get_height() // 2))
            lx += title.get_width() + px(16)
        if live and lx + badge_w + pill_w < x:
            lx += p.badge(scr, lx, cy, "LIVE", ui.G_LIVE) + px(8)
        if self.current is not None and lx + pill_w < x:     # (waiting: the big screen shows it)
            lx += p.pill(scr, lx, cy, label, color, pulse=ui.pulse(1.4) if live else 0.0) + px(8)
        if self.rec.active:
            rl = f"REC {fmt_time(self.rec.elapsed)}"
            if lx + p.f_small_b.size(rl)[0] + px(44) < x:
                p.pill(scr, lx, cy, rl, RED, pulse=ui.pulse(1.0))

        # right: the keys
        for spec in specs:
            if spec == "meter":
                self.draw_meter(pygame.Rect(x, cy - bh // 2, mt_w, bh))
                x += mt_w + gap
                continue
            if spec == "sep":
                pygame.draw.line(scr, (52, 56, 86), (x + sep // 2, cy - px(11)), (x + sep // 2, cy + px(11)))
                x += sep
                continue
            if spec == "slider":
                self.draw_slider(pygame.Rect(x, cy - bh // 2, sl_w, bh))
                x += sl_w
                continue
            key, icon_name, tip, toggled, color = spec
            r = pygame.Rect(x, cy - bh // 2, bw, bh)
            cols = self.key_colors(key, toggled, color)
            state = ("pressed" if self.pressed == key else "hover" if self.hover == key
                     else ("on" if cols else "normal"))
            top = p.key(scr, r, state, cols, glow=bool(cols) and key == "rec")
            self.draw_key_face(top, icon_name, cols, color, key)
            self.buttons.append((key, r, tip))
            x += bw + gap

    # letters printed on the keys, like a real keyboard
    KEY_LEGEND = {"link": "L", "stream": "F2", "full": "F11", "shot": "F12", "rec": "F9", "flip": "R",
                  "sharpen": "S", "pin": "T", "micsrc": "V", "mute": "M", "stats": "F1", "folder": "O",
                  "help": "H", "sound": "A"}

    def key_colors(self, key, toggled, color):
        """Brand gradient for a key that is ON (None = a normal dark key)."""
        if not toggled:
            return None
        if key == "link":
            return {"usb": ui.G_USB, "wifi": ui.G_WIFI}.get(self.s.link_mode, ui.G_AUTO)
        if key == "rec":
            return ui.G_LIVE
        if key == "micsrc":
            return ui.G_LIVE if color == RED else ui.G_WARN if color == AMBER else ui.G_GOOD
        if key == "mute":
            return ui.G_WARN
        return ui.G_USB

    def draw_key_face(self, top, icon_name, cols, color, key):
        p, scr = self.p, self.screen
        fg = (255, 255, 255) if cols else (color or (214, 218, 236))
        if icon_name == "HD":
            surf = p.text(p.f_hd, "HD", fg if cols else DIM)
        else:
            surf = p.icon(icon_name, fg)
        legend = self.KEY_LEGEND.get(key)
        if legend:
            lt = p.text(p.f_tiny, legend, (236, 236, 255) if cols else FAINT)
            scr.blit(lt, (top.left + p.px(5), top.top + p.px(2)))
            scr.blit(surf, (top.centerx - surf.get_width() // 2 + p.px(3),
                            top.centery - surf.get_height() // 2 + p.px(4)))
        else:
            p.blit_center(scr, surf, top)

    def _logo(self, size):
        cache = self.__dict__.setdefault("_logos", {})
        if size not in cache:
            cache[size] = pygame.transform.smoothscale(ui.make_window_icon().convert_alpha(), (size, size))
        return cache[size]

    def draw_slider(self, r):
        p, scr = self.p, self.screen
        px = p.px
        self.slider_rect = r
        vol = self.cfg["volume"]
        track = pygame.Rect(r.left + px(8), r.centery - px(3), r.width - px(56), px(6))
        frac = vol / 150
        cols = ((96, 100, 126), (72, 76, 100)) if self.audio.muted else (ui.G_WARN if vol > 100 else ui.G_USB)
        p.meter_bar(scr, track, frac, cols)
        mark = track.left + int(track.width * 100 / 150)          # 100 % mark
        pygame.draw.line(scr, FAINT, (mark, track.top - px(4)), (mark, track.bottom + px(3)))
        knob = (track.left + int(track.width * frac), track.centery)
        active = self.hover == "slider" or self.dragging
        if active:
            p.blit_glow(scr, knob, cols[1], px(10), 110)
        pygame.draw.circle(scr, (6, 7, 16), (knob[0], knob[1] + px(1)), px(8))
        pygame.draw.circle(scr, (255, 255, 255) if active else (226, 228, 240), knob, px(7))
        pygame.draw.circle(scr, cols[0], knob, px(3))
        t = p.text(p.f_small_b, "mute" if self.audio.muted else f"{vol}%", TEXT if active else DIM)
        scr.blit(t, (track.right + px(12), r.centery - t.get_height() // 2))

    def level_fraction(self):
        """Game sound level 0..1 on a dB scale (-50 dB .. 0 dB)."""
        lv = self.router.level if self.live else 0.0
        if lv <= 0.0:
            return 0.0
        return min(1.0, max(0.0, (20 * math.log10(lv) + 50) / 50))

    def draw_meter(self, r):
        """A key with 5 small bars: the game sound level (click = sound panel)."""
        p, scr = self.p, self.screen
        self.meter_rect = r
        cols = ui.G_GOOD if self.show_sound else None
        state = ("pressed" if self.pressed == "sound" else "hover" if self.hover == "sound"
                 else ("on" if cols else "normal"))
        top = p.key(scr, r, state, cols)
        scr.blit(p.text(p.f_tiny, "A", (236, 236, 255) if cols else FAINT), (top.left + p.px(5), top.top + p.px(2)))
        frac = self.level_fraction()
        n, bw, gap = 5, p.px(3), p.px(2)
        x = top.centerx - (n * bw + (n - 1) * gap) // 2 + p.px(3)
        base = top.centery + p.px(9)
        for i in range(n):
            h = p.px(4 + i * 3)
            lit = frac >= (i + 0.5) / n
            col = (RED if i == 4 else AMBER if i == 3 else GREEN) if lit else (70, 74, 104)
            if cols and not lit:
                col = (20, 90, 70)
            pygame.draw.rect(scr, col, (x, base - h, bw, h), border_radius=1)
            x += bw + gap

    def dim_area(self, area):
        """Darken the window behind a panel."""
        self.screen.blit(self.p.gradient(area.size, ((0, 0, 8), (0, 0, 0)), alpha=150), area.topleft)

    def close_hint(self, box, keys):
        p = self.p
        t = p.text(p.f_small, "to close", FAINT)
        kw = p.keycaps_width(keys, "or")
        cy = box.bottom - p.px(26)
        x = box.right - p.px(24) - t.get_width() - p.px(8) - kw
        p.keycaps(self.screen, x, cy, keys, sep="or")
        self.screen.blit(t, (x + kw + p.px(8), cy - t.get_height() // 2))

    def draw_sound_panel(self, area):
        p, scr, rt = self.p, self.screen, self.router
        px = p.px
        self.dim_area(area)
        w = min(area.width - px(20), px(690))
        h = min(area.height - px(20), px(372))
        box = pygame.Rect(0, 0, w, h)
        box.center = area.center
        p.card(scr, box, ui.G_GOOD, 18)
        x0, y = box.left + px(28), box.top + px(22)
        col2 = x0 + px(200)
        ic = p.icon("sound", ui.G_GOOD[0])
        t = p.gradient_text(p.f_h1, "Sound", ((255, 255, 255), (140, 240, 200)))
        scr.blit(ic, (x0, y + t.get_height() // 2 - ic.get_height() // 2))
        scr.blit(t, (x0 + ic.get_width() + px(10), y))
        y += t.get_height() + px(16)

        def row(title, value, color, note=""):
            nonlocal y
            scr.blit(p.text(p.f_ui_b, title, DIM), (x0, y))
            scr.blit(p.text(p.f_ui, value, color), (col2, y))
            y += px(24)
            if note:
                scr.blit(p.text(p.f_small, note, FAINT), (col2, y - px(2)))
                y += px(22)
            y += px(8)

        scr.blit(p.text(p.f_ui_b, "Game sound (phone)", DIM), (x0, y))
        p.meter_bar(scr, pygame.Rect(col2, y + px(6), box.right - col2 - px(32), px(10)),
                    self.level_fraction(), ui.G_GOOD)
        y += px(36)

        if rt.cable_ok:
            row("To the stream", "VB-Audio cable - always on, even when the laptop is muted", GREEN,
                "In TikTok LIVE Studio / OBS:  Desktop audio = CABLE Input")
        elif rt.cable_name:
            row("To the stream", "Cable output switched OFF", AMBER, "Right-click → Send game sound to stream")
        else:
            row("To the stream", "via laptop speakers (Desktop audio)", AMBER,
                "Install VB-Audio Virtual Cable to stream with the laptop muted")
        laptop = "OFF (muted)" if self.audio.muted else f"ON  {self.cfg['volume']} %"
        row("Laptop speakers", laptop, AMBER if self.audio.muted else GREEN,
            (self.audio.device_name or "-") + "   ·   M = on/off")
        if rt.mic_source != "off" and rt.cable_ok and rt.mic_ready:
            state = "MUTED (N to unmute)" if rt.mic_muted else f"ON - in the stream  ({self.cfg['mic_gain']} %)"
            src = rt.laptop_mic.device_name if rt.effective_mic == "laptop" else "Phone mic"
            if rt.mic_source == "auto":
                src = "Auto: " + src
            scr.blit(p.text(p.f_ui_b, "Microphone (V)", DIM), (x0, y))
            scr.blit(p.text(p.f_ui, f"{src}  →  {state}", RED if rt.mic_muted else GREEN), (col2, y))
            y += px(28)
            lv = 0.0 if rt.mic_muted or rt.mic_level <= 0 else min(1.0, max(0.0, (20 * math.log10(rt.mic_level) + 50) / 50))
            p.meter_bar(scr, pygame.Rect(col2, y, box.right - col2 - px(32), px(8)), lv, ui.G_USB)
            y += px(16)
            scr.blit(p.text(p.f_small, "Keep the Mic in TikTok / OBS OFF, so your voice is not there twice.", FAINT),
                     (col2, y))
            y += px(28)
        elif rt.mic_source == "phone":
            row("Microphone (V)", "Phone mic selected, but the phone sends no mic", AMBER,
                self.phone_mic_help())
        elif rt.mic_source == "laptop":
            row("Microphone (V)", "Laptop mic selected, but it cannot be opened", AMBER,
                rt.laptop_mic.error or "Check Windows Settings > Privacy > Microphone")
        else:
            row("Microphone (V)", "none from this app - TikTok LIVE Studio / OBS mic is used", TEXT,
                "Press V to send the Laptop or Phone mic from this app instead")
        self.close_hint(box, ["Esc", "A"])

    def draw_statusbar(self, rect):
        p, scr, s = self.p, self.screen, self.s
        px = p.px
        scr.blit(p.gradient(rect.size, ((14, 15, 30), (8, 9, 18))), rect.topleft)
        pygame.draw.line(scr, (40, 44, 70), rect.topleft, (rect.right, rect.top))
        cy = rect.centery
        x = px(12)
        if self.live:
            wifi = "wi" in (s.link_name or "").lower()
            ic = p.icon("wifi" if wifi else "usb", ui.G_WIFI[0] if wifi else ui.G_USB[0], "small")
            scr.blit(ic, (x, cy - ic.get_height() // 2))
            x += ic.get_width() + px(7)
            vw, vh = s.video_size
            dec = "GPU decode" if s.decoder_name in ("cuda", "d3d11va") else "CPU decode"
            left = [f"{s.device_kind} · {s.link_name}", s.codec or "H.264", f"{vw}×{vh}",
                    f"{self.fps:.0f} fps", f"{self.mbps:.1f} Mbps", dec]
        else:
            left = ["Not mirroring"]
        for i, seg in enumerate(left):
            if i:
                pygame.draw.circle(scr, FAINT, (x + px(6), cy), max(1, px(1.5)))
                x += px(13)
            t = p.text(p.f_small_b if i == 0 else p.f_small, seg, TEXT if i == 0 else DIM)
            scr.blit(t, (x, cy - t.get_height() // 2))
            x += t.get_width() + px(6)

        right = []
        if self.rec.active:
            right.append((f"REC {fmt_time(self.rec.elapsed)}  {self.rec.size_mb:.0f} MB", RED))
        if self.live:
            heat = s.thermal
            if heat and s.device_kind in ("iPhone", "Android app"):
                right.append((f"Phone heat: {heat.capitalize()}", HEAT_COLORS.get(heat, DIM)))
            right.append((f"Audio {self.audio.buffered_ms:.0f} ms", DIM))
        rt = self.router
        if rt.mic_source == "off":
            right.append(("Mic: from TikTok/OBS", DIM))
        elif rt.mic_muted:
            right.append((f"{MIC_LABEL[rt.mic_source]}: MUTED", RED))
        elif not rt.mic_ready:
            right.append((f"{MIC_LABEL[rt.mic_source]}: not available", AMBER))
        elif rt.mic_source == "auto":
            right.append((f"Auto mic: {'phone' if rt.effective_mic == 'phone' else 'laptop'}", GREEN))
        else:
            right.append((f"{MIC_LABEL[rt.mic_source]}: on", GREEN))
        if self.router.cable_ok:
            right.append(("Stream sound: cable", GREEN))
        right.append(("Laptop sound off" if self.audio.muted else f"Laptop {self.cfg['volume']}%",
                      AMBER if self.audio.muted else DIM))
        x = rect.right - px(12)
        for text, col in reversed(right):
            t = p.text(p.f_small, text, DIM if col in (DIM, GREEN) else col)
            x -= t.get_width()
            if x < px(12):
                break
            scr.blit(t, (x, cy - t.get_height() // 2))
            x -= px(11)
            pygame.draw.circle(scr, FAINT if col == DIM else col, (x + px(4), cy), px(3))
            x -= px(14)

    # ---------------------------------------------------------------- waiting screen
    def draw_waiting(self, area):
        """No picture yet: animated phone -> laptop link, 3 step cards, connection keys."""
        p, scr, s = self.p, self.screen, self.s
        px = p.px
        st, found = s.state, s.found
        p.background(scr, area)
        title = {"iphone": "Start the broadcast", "iphone_wifi": "iPhone is on Wi-Fi - start the broadcast",
                 "android_unauth": "Tap Allow on the Android phone",
                 "android_error": "Android phone found - could not start"}.get(found, "Connect your phone")
        if st == ST_CONNECTED:
            title = "Almost there..."
        title_cols = ((255, 255, 255), (176, 168, 255))
        label, color = self.status_pill()
        if area.width < px(460) or area.height < px(360):          # tiny window: one line
            t = p.gradient_text(p.f_h1, title, title_cols)
            p.blit_center(scr, t, area)
            return

        wide = area.width >= px(860)
        steps = [("Connect", "USB cable or the same Wi-Fi.  Android: USB debugging ON", st != ST_NO_USB),
                 ("Start", "Den-Dev Live app → USB or Wi-Fi → Start mirroring", st == ST_CONNECTED),
                 ("Play", "Open your game - the picture appears here", False)]
        step_h = px(116) if wide else 3 * px(60) + 2 * px(8)
        show_hero = area.height >= px(640) or (wide and area.height >= px(600))
        hero_h = px(150) if show_hero else 0
        content = hero_h + px(52) + px(40) + step_h + px(24) + px(48) + px(46)
        y = area.top + max(px(14), (area.height - content - px(40)) // 2)
        cx = area.centerx
        mode_cols = {"usb": ui.G_USB, "wifi": ui.G_WIFI}.get(s.link_mode, ui.G_AUTO)
        if show_hero:
            self.draw_hero(pygame.Rect(cx - px(210), y, px(420), hero_h), mode_cols)
            y += hero_h
        t = p.gradient_text(p.f_hero, title, title_cols)
        if t.get_width() > area.width - px(40):
            t = p.gradient_text(p.f_h1, title, title_cols)
        scr.blit(t, (cx - t.get_width() // 2, y))
        y += t.get_height() + px(8)
        pw = p.f_small_b.size(label)[0] + px(44)
        p.pill(scr, cx - pw // 2, y + px(13), label, color, pulse=ui.pulse(1.6))
        y += px(44)

        # the 3 steps
        rows, active_found = [], False
        for name, detail, done in steps:
            active = not done and not active_found
            active_found = active_found or active
            rows.append((name, detail, done, active))
        if wide:
            gapx = px(16)
            cw = min(px(290), (area.width - px(60) - 2 * gapx) // 3)
            x0 = cx - (3 * cw + 2 * gapx) // 2
            for i, row in enumerate(rows):
                self.draw_step(pygame.Rect(x0 + i * (cw + gapx), y, cw, step_h), i + 1, *row, mode_cols, True)
        else:
            cw = min(px(580), area.width - px(48))
            for i, row in enumerate(rows):
                self.draw_step(pygame.Rect(cx - cw // 2, y + i * px(68), cw, px(60)), i + 1, *row, mode_cols, False)
        y += step_h + px(24)

        # connection keys (click them, or press L)
        self.draw_link_picker(cx, y + px(20))
        y += px(54)

        tip = "Tip: keep AssistiveTouch ON for a sharp game picture (Settings › Accessibility › Touch)"
        if found == "android_error" and s.hint:
            tip = "Problem: " + s.hint
        elif found == "iphone_wifi":
            tip = ("Not answering? Install the NEW Den-Dev Live app (Sideloadly), allow Local Network, "
                   "then Start Broadcast")
        elif found == "android_unauth":
            tip = "On the phone: tick 'Always allow from this computer' → Allow"
        elif not found and st == ST_NO_USB and s.wifi_allowed:
            tip = "Wi-Fi: phone and laptop on the same Wi-Fi, start mirroring in the app, press W to search"
        for ln in p.wrap(p.f_small, tip, min(px(660), area.width - px(60)))[:2]:
            t = p.text(p.f_small, ln, DIM)
            scr.blit(t, (cx - t.get_width() // 2, y))
            y += t.get_height() + px(2)

        # bottom: keyboard hints as keycaps
        hints = [(["W"], "Find on Wi-Fi"), (["F2"], "Stream Mode"), (["H"], "Shortcuts"),
                 (["Right-click"], "All options")]
        def hint_w(h):
            return p.keycaps_width(h[0]) + px(7) + p.f_small.size(h[1])[0]
        while hints and sum(hint_w(h) for h in hints) + px(26) * (len(hints) - 1) > area.width - px(32):
            hints.pop()
        hy = max(y + px(26), area.bottom - px(26))
        if hy <= area.bottom - px(14):
            x = cx - (sum(hint_w(h) for h in hints) + px(26) * (len(hints) - 1)) // 2
            for keys, text in hints:
                x += p.keycaps(scr, x, hy, keys) + px(7)
                t = p.text(p.f_small, text, DIM)
                scr.blit(t, (x, hy - t.get_height() // 2))
                x += t.get_width() + px(26)

    def draw_hero(self, rect, cols):
        """Phone ... laptop with a moving link (green when connected)."""
        p, scr, s = self.p, self.screen, self.s
        px = p.px
        now = time.monotonic()
        cy = rect.centery
        connected = s.state == ST_CONNECTED
        found = s.state != ST_NO_USB
        phone_c = (rect.left + px(72), cy)
        lap_c = (rect.right - px(84), cy)

        # rings around the phone (searching)
        size = px(230)
        ring = pygame.Surface((size, size), pygame.SRCALPHA)
        for k in range(3):
            ph = (now / 2.4 + k / 3) % 1.0
            pygame.draw.circle(ring, (*cols[0], int(150 * (1 - ph))), (size // 2, size // 2),
                               int(px(38) + ph * px(72)), max(1, px(2)))
        scr.blit(ring, (phone_c[0] - size // 2, phone_c[1] - size // 2))
        p.blit_glow(scr, phone_c, cols[1], px(46), 80)

        # phone
        body = pygame.Rect(0, 0, px(46), px(84))
        body.center = phone_c
        scr.blit(p.gradient(body.size, cols, radius=px(10)), body.topleft)
        screen_r = body.inflate(-px(6), -px(6))
        pygame.draw.rect(scr, (10, 11, 24), screen_r, border_radius=px(7))
        notch = pygame.Rect(0, 0, px(14), px(4))
        notch.midtop = (body.centerx, screen_r.top + px(4))
        pygame.draw.rect(scr, (44, 48, 76), notch, border_radius=px(2))
        p.blit_center(scr, p.icon("stream", cols[0]), screen_r)

        # laptop
        lap = pygame.Rect(0, 0, px(104), px(64))
        lap.center = (lap_c[0], lap_c[1] - px(6))
        p.blit_glow(scr, lap.center, cols[0], px(52), 55)
        pygame.draw.rect(scr, (56, 60, 92), lap, border_radius=px(6))
        inner = lap.inflate(-px(6), -px(6))
        scr.blit(p.gradient(inner.size, ((20, 22, 44), (10, 11, 22)), radius=px(4)), inner.topleft)
        p.blit_center(scr, self._logo(px(26)), inner)
        base = [(lap.left - px(10), lap.bottom + px(2)), (lap.right + px(10), lap.bottom + px(2)),
                (lap.right + px(4), lap.bottom + px(9)), (lap.left - px(4), lap.bottom + px(9))]
        pygame.draw.polygon(scr, (70, 74, 108), base)

        # the link between them
        x1, x2 = body.right + px(18), lap.left - px(20)
        n = max(3, (x2 - x1) // px(12))
        spot = (now * 0.7) % 1.0
        for i in range(n + 1):
            x = int(x1 + (x2 - x1) * i / n)
            if connected:
                pygame.draw.circle(scr, GREEN, (x, cy), px(2.5))
                continue
            b = max(0.0, 1 - abs(i / n - spot) * 5)
            col = ui.mix((52, 56, 86), cols[0] if found else (130, 136, 170), b)
            pygame.draw.circle(scr, col, (x, cy), int(px(2) + b * px(2)))
        mid = ((x1 + x2) // 2, cy - px(22))
        if connected:
            p.blit_glow(scr, (mid[0], cy), GREEN, px(14), 90)
            pygame.draw.circle(scr, GREEN, (mid[0], cy), px(11))
            p.blit_center(scr, p.icon("check", (8, 30, 18), "small"), pygame.Rect(mid[0] - px(11), cy - px(11), px(22), px(22)))
        else:
            wifi = s.link_mode == "wifi" or "wi" in (s.link_name or "").lower()
            p.blit_center(scr, p.icon("wifi" if wifi else "usb" if s.link_mode == "usb" else "linkauto", DIM),
                          pygame.Rect(mid[0] - px(12), mid[1] - px(12), px(24), px(24)))

    def draw_step(self, r, n, name, detail, done, active, cols, vertical):
        p, scr = self.p, self.screen
        px = p.px
        accent = ui.G_GOOD if done else (cols if active else None)
        if active:
            p.blit_glow(scr, r.center, cols[0], max(r.w, r.h) * 0.45, 26)
        p.card(scr, r, accent, 14)
        if active:
            pygame.draw.rect(scr, ui.mix(LINE, cols[0], 0.6), r, width=1, border_radius=px(14))
        tag = ("DONE", ui.G_GOOD) if done else (("NOW", cols) if active else None)
        fg = TEXT if done or active else DIM
        if vertical:
            c = (r.left + px(30), r.top + px(32))
            p.check_circle(scr, c, done, active, n, cols)
            t = p.text(p.f_h2_b, name, fg)
            scr.blit(t, (c[0] + px(24), c[1] - t.get_height() // 2))
            if tag:
                tw = p.f_key.size(tag[0])[0] + px(16)
                p.badge(scr, r.right - tw - px(14), c[1], tag[0], tag[1])
            yy = r.top + px(60)
            for ln in p.wrap(p.f_small, detail, r.w - px(36))[:3]:
                t = p.text(p.f_small, ln, DIM if done or active else FAINT)
                scr.blit(t, (r.left + px(18), yy))
                yy += t.get_height() + px(1)
        else:
            c = (r.left + px(30), r.centery)
            p.check_circle(scr, c, done, active, n, cols)
            t = p.text(p.f_ui_b, name, fg)
            scr.blit(t, (c[0] + px(26), r.top + px(9)))
            lines = p.wrap(p.f_small, detail, r.w - px(140))
            t2 = p.text(p.f_small, lines[0] + (" ..." if len(lines) > 1 else ""), DIM if done or active else FAINT)
            scr.blit(t2, (c[0] + px(26), r.top + px(31)))
            if tag:
                tw = p.f_key.size(tag[0])[0] + px(16)
                p.badge(scr, r.right - tw - px(14), r.centery, tag[0], tag[1])

    def draw_link_picker(self, cx, cy):
        """Auto / USB / Wi-Fi as three big keys (same as the L key)."""
        p, scr, s = self.p, self.screen, self.s
        px = p.px
        opts = [("link_auto", "linkauto", "Auto", ui.G_AUTO), ("link_usb", "usb", "USB", ui.G_USB),
                ("link_wifi", "wifi", "Wi-Fi", ui.G_WIFI)]
        label = p.text(p.f_small_b, "CONNECTION", FAINT)
        kw, kh, gap = px(100), px(40), px(10)
        total = label.get_width() + px(16) + 3 * kw + 2 * gap + px(16) + p.keycaps_width(["L"])
        x = cx - total // 2
        scr.blit(label, (x, cy - label.get_height() // 2))
        x += label.get_width() + px(16)
        for key, icon, name, g in opts:
            mode = key[5:]
            on = s.link_mode == mode
            cols = g if on else None
            r = pygame.Rect(x, cy - kh // 2, kw, kh)
            state = "pressed" if self.pressed == key else "hover" if self.hover == key else ("on" if on else "normal")
            top = p.key(scr, r, state, cols, glow=on)
            fg = (255, 255, 255) if on else (200, 205, 228)
            ic, t = p.icon(icon, fg), p.text(p.f_ui_b, name, fg)
            w = ic.get_width() + px(8) + t.get_width()
            xx = top.centerx - w // 2
            scr.blit(ic, (xx, top.centery - ic.get_height() // 2))
            scr.blit(t, (xx + ic.get_width() + px(8), top.centery - t.get_height() // 2))
            self.buttons.append((key, r, f"Connection: {LINK_LABEL[mode]}  (L)"))
            x += kw + gap
        p.keycap(scr, x + px(6), cy, "L")

    def draw_stats(self, area):
        p, s, a = self.p, self.s, self.audio
        vw, vh = s.video_size
        lines = [
            f"{self.fps:5.1f} fps   {self.mbps:5.2f} Mbps   {s.codec}",
            f"video {vw}x{vh}  orient {s.orientation}  window {area.width}x{area.height}",
            f"decode[{s.decoder_name}] {s.decode_ms:4.1f} ms  draw {s.render_ms:4.1f} ms  window {s.window_ms:4.1f} ms",
            f"late frames skipped {s.frames_skipped}",
            f"audio laptop: {a.device_name}  stream: {self.router.stream.device_name or '-'}  channel: {s.audio_channel}",
            f"sync: {s.sync_text or '-'}",
            f"audio buffer {a.buffered_ms:3.0f}/{a.target_ms} ms  underruns {a.underruns}  skips {a.skips}  "
            f"speed fixes {a.corrections}",
            f"phone: {s.info or '-'}",
        ]
        if self.rec.active:
            lines.append(f"recording [{self.rec.encoder_name}] {self.rec.frames} frames, dropped {self.rec.dropped}")
        surfs = [p.text(p.f_mono, line, (150, 226, 255)) for line in lines]
        w = max(x.get_width() for x in surfs) + p.px(28)
        h = sum(x.get_height() + p.px(2) for x in surfs) + p.px(22)
        box = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(box, (8, 9, 22, 215), box.get_rect(), border_radius=p.px(12))
        pygame.draw.rect(box, (70, 76, 116, 255), box.get_rect(), width=1, border_radius=p.px(12))
        box.blit(p.gradient((w - p.px(24), p.px(2)), ui.G_USB, horizontal=True), (p.px(12), 0))
        y = p.px(12)
        for x in surfs:
            box.blit(x, (p.px(14), y))
            y += x.get_height() + p.px(2)
        self.screen.blit(box, (area.left + p.px(12), area.top + p.px(12)))

    def draw_help(self, area):
        """Keyboard shortcuts: every key drawn as a keycap."""
        p, scr = self.p, self.screen
        px = p.px
        self.dim_area(area)
        arrows = {"Up": "↑", "Down": "↓"}
        rows = []
        for k, d in HELP_ROWS:
            keys = [arrows.get(x.strip(), x.strip()) for x in k.replace(", ", " / ").split(" / ")]
            rows.append((keys, d))
        rh = px(34)

        def widths(part):
            kw_ = max(p.keycaps_width(k) for k, _ in part)
            return kw_, kw_ + px(18) + max(p.f_ui.size(d)[0] for _, d in part)
        half = math.ceil(len(rows) / 2)
        cols2 = [widths(rows[:half]), widths(rows[half:])]
        ncol = 2 if cols2[0][1] + cols2[1][1] + px(40) + px(56) <= area.width - px(20) else 1
        per = half if ncol == 2 else len(rows)
        colinfo = cols2 if ncol == 2 else [widths(rows)]
        w = min(area.width - px(20), sum(c[1] for c in colinfo) + (ncol - 1) * px(40) + px(56))
        h = min(area.height - px(20), per * rh + px(130))
        box = pygame.Rect(0, 0, w, h)
        box.center = area.center
        p.card(scr, box, ui.G_USB, 18)
        ic = p.icon("keyboard", ui.G_USB[0])
        t = p.gradient_text(p.f_h1, "Keyboard shortcuts", ((255, 255, 255), (176, 168, 255)))
        scr.blit(ic, (box.left + px(28), box.top + px(20) + t.get_height() // 2 - ic.get_height() // 2))
        scr.blit(t, (box.left + px(28) + ic.get_width() + px(10), box.top + px(20)))
        sub = p.text(p.f_small, "The letter printed on each button on top is its key.", DIM)
        scr.blit(sub, (box.left + px(28), box.top + px(24) + t.get_height()))
        y0 = box.top + px(84)
        for i, (keys, d) in enumerate(rows):
            c, ri = divmod(i, per)
            kw = colinfo[c][0]
            x = box.left + px(28) + (colinfo[0][1] + px(40) if c else 0)
            y = y0 + ri * rh
            if y + rh > box.bottom - px(36):
                continue
            p.keycaps(scr, x, y + rh // 2, keys)
            font = p.f_ui if x + kw + px(18) + p.f_ui.size(d)[0] <= box.right - px(20) else p.f_small
            t = p.text(font, d, TEXT)
            scr.blit(t, (x + kw + px(18), y + rh // 2 - t.get_height() // 2))
        self.close_hint(box, ["Esc", "H"])

    def draw_toast(self, area):
        if not self.toasts:
            return
        text, color, t0 = self.toasts[-1]
        age = time.monotonic() - t0
        if age > 2.8:
            self.toasts = []
            self.dirty = True
            return
        p = self.p
        px = p.px
        t = p.text(p.f_ui_b, text, TEXT)
        w, h = t.get_width() + px(56), t.get_height() + px(18)
        box = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(box, (18, 20, 40, 240), box.get_rect(), border_radius=h // 2)
        pygame.draw.rect(box, (*ui.mix(LINE, color, 0.55), 255), box.get_rect(), width=1, border_radius=h // 2)
        pygame.draw.circle(box, (*color[:3], 70), (px(22), h // 2), px(9))
        pygame.draw.circle(box, color, (px(22), h // 2), px(5))
        box.blit(t, (px(38), (h - t.get_height()) // 2))
        rise = int(px(10) * max(0.0, 1 - age / 0.18))           # slides up a little when it appears
        if age > 2.3:
            box.set_alpha(int(255 * (2.8 - age) / 0.5))
        self.screen.blit(box, (area.centerx - w // 2, area.bottom - h - px(26) + rise))
        self.dirty = True                                 # keep animating

    def draw_tooltip(self):
        if not self.hover or self.hover == "slider" or time.monotonic() - self.hover_since < 0.5:
            return
        buttons = self.buttons
        if self.hover == "sound" and self.meter_rect:
            buttons = buttons + [("sound", self.meter_rect, "Game sound level - click for the sound panel (A)")]
        for key, r, tip in buttons:
            if key != self.hover:
                continue
            import re
            p = self.p
            px = p.px
            keys = None
            m = re.search(r"\s*\((F\d+|[A-Z])\)\s*$", tip)
            if m:
                keys, tip = [m.group(1)], tip[:m.start()]
            else:
                m = re.search(r"click / ([A-Z]) to switch", tip)
                if m:
                    keys = [m.group(1)]
            t = p.text(p.f_small, tip, TEXT)
            kwid = p.keycaps_width(keys) + px(12) if keys else 0
            box = pygame.Rect(0, 0, t.get_width() + px(22) + kwid, max(t.get_height() + px(14), px(34)))
            box.midtop = (r.centerx, r.bottom + px(8))
            box.right = min(box.right, self.screen.get_width() - px(4))
            box.left = max(box.left, px(4))
            if box.bottom > self.screen.get_height() - px(4):
                box.bottom = r.top - px(8)
            p.panel(self.screen, box, (22, 24, 46), 9, (72, 78, 120))
            self.screen.blit(t, (box.left + px(11), box.centery - t.get_height() // 2))
            if keys:
                p.keycaps(self.screen, box.left + px(11) + t.get_width() + px(12), box.centery - px(1), keys)
            self.tip_shown = True
            return

    def draw(self):
        toolbar, area, statusbar = self.layout()
        self.s.target_size = area.size
        self.buttons, self.slider_rect, self.meter_rect = [], None, None
        scr = self.screen
        if self.current is not None:
            surf = self.current[0]
            sw, sh = surf.get_size()
            scale = min(area.width / sw, area.height / sh)
            if abs(scale - 1.0) > 0.01:                   # window changed since this frame was made
                surf = pygame.transform.smoothscale(surf, (max(1, int(sw * scale)), max(1, int(sh * scale))))
                sw, sh = surf.get_size()
            if (sw, sh) != area.size:
                scr.fill((0, 0, 0), area)                 # black bars only when needed
            self.video_rect = pygame.Rect(area.left + (area.width - sw) // 2, area.top + (area.height - sh) // 2,
                                          sw, sh)
            scr.blit(surf, self.video_rect.topleft)
        else:
            self.video_rect = None
            self.draw_waiting(area)
        if toolbar:
            self.draw_toolbar(toolbar)
        if statusbar:
            self.draw_statusbar(statusbar)
        if self.cfg["show_stats"]:
            self.draw_stats(area)
        if self.show_help:
            self.draw_help(area)
        if self.show_sound:
            self.draw_sound_panel(area)
        self.draw_toast(area)
        self.draw_tooltip()

    # ================================================================ main loop
    def tick_stats(self):
        now = time.perf_counter()
        dt = now - self._tick_t
        if dt < 1.0:
            return False
        s = self.s
        self.fps = (s.frames_in - self._tick_frames) / dt
        self.mbps = (s.bytes_total - self._tick_bytes) * 8 / dt / 1e6
        shown = self._shown / dt
        self._tick_frames, self._tick_bytes, self._shown, self._tick_t = s.frames_in, s.bytes_total, 0, now
        self._log_tick += 1
        if self.live and self._log_tick % 5 == 0:     # console log every ~5 s
            a = self.audio
            vw, vh = s.video_size
            print(f"[mirror] {time.strftime('%H:%M:%S')} fps {self.fps:.1f} (shown {shown:.1f}) | "
                  f"{self.mbps:.2f} Mbps | video {vw}x{vh} | {self.mode} | "
                  f"decode[{s.decoder_name}] {s.decode_ms:.1f} ms + draw {s.render_ms:.1f} ms"
                  f" + window {s.window_ms:.1f} ms | late skipped {s.frames_skipped} | "
                  f"audio buf {a.buffered_ms:.0f}/{a.target_ms} ms, underruns {a.underruns}, skips {a.skips}, "
                  f"speed fixes {a.corrections}{' MUTED' if a.muted else ''}"
                  f"{' | REC ' + fmt_time(self.rec.elapsed) if self.rec.active else ''}", flush=True)
            print(f"[mic] {time.strftime('%H:%M:%S')} {self.router.mic_report()}", flush=True)
        return True

    def run(self):
        s = self.s
        while s.running:
            self.handle_events()
            while self.messages:
                self.toast(*self.messages.popleft())
            while s.notices:
                text, kind = s.notices.popleft()
                self.toast(text, {"good": GREEN, "warn": AMBER}.get(kind, ACCENT), force=True)
            if s.hosts_changed:
                s.hosts_changed = False
                self.cfg["wifi_hosts"], self.cfg["android_hosts"] = list(s.wifi_hosts), list(s.android_hosts)
                self.save()

            # Stream Mode follows the iPhone picture size (portrait <-> landscape)
            if self.mode == "stream" and self.stream_window_size() != self.stream_size:
                self.set_window()

            with s.lock:
                seq, arr, fw = s.frame_seq, s.frame, s.frame_width
            if seq != self.last_seq:
                self.last_seq = seq
                self.dirty = True
                if arr is None:
                    self.current = None
                else:
                    h, aw = arr.shape[:2]
                    w = min(fw or aw, aw)                     # the array may be padded wider
                    surf = pygame.image.frombuffer(arr, (w, h), "BGRA", aw * 4)
                    surf.set_alpha(None)                      # opaque: no per-pixel blending (faster)
                    self.current = (surf, arr)
                    self._shown += 1

            if self.tick_stats() and (self.mode == "normal" or self.overlay_visible or self.cfg["show_stats"]):
                self.dirty = True                         # status bar / timers once per second
            if self.current is None and time.monotonic() >= self._anim_at:
                self._anim_at = time.monotonic() + 1 / 30
                self.dirty = True
            sig = (s.state, self.current is None)
            if sig != self.last_sig:
                self.last_sig = sig
                self.dirty = True

            if self.dirty:
                self.dirty = False
                t0 = time.perf_counter()
                self.draw()
                pygame.display.flip()
                s.window_ms = (time.perf_counter() - t0) * 1000
            # Sleep until the video thread has a new frame (or 10 ms for input).
            s.frame_ready.wait(0.010)
            s.frame_ready.clear()

        self.shutdown()

    def shutdown(self):
        if self.rec.active:
            print("[rec] finishing the recording file...", flush=True)
            self.rec.stop(wait_s=15)
        if self.mode == "normal":
            self.windowed_size = self.screen.get_size()
        self.save()
        self.router.close()
        pygame.quit()


def main():
    parser = argparse.ArgumentParser(description="Den-Dev Live receiver (iPhone + Android, USB + Wi-Fi)")
    parser.add_argument("--version", action="version", version=f"Den-Dev Live {VERSION}")
    parser.add_argument("--tcp", help="debug: connect to HOST:PORT instead of usbmux")
    args = parser.parse_args()
    print(f"Den-Dev Live {VERSION}", flush=True)
    # Python lets one thread run at a time. Switch every 1 ms (not 5 ms), so the sound
    # threads never wait long behind the picture work -> no clicks on a busy laptop.
    import sys as _sys
    _sys.setswitchinterval(0.001)
    # Only one copy: two copies take the phone from each other every second.
    import ctypes
    import sys
    k = ctypes.windll.kernel32
    once = k.CreateMutexW(None, False, "DenDevLive.Receiver.Once")
    running = k.GetLastError() == 183                                # ERROR_ALREADY_EXISTS
    if not getattr(sys, "_dendev_launch", False):                     # also a copy started by the .exe
        other = k.OpenMutexW(0x00100000, False, "DenDevLive.Laptop.Once")   # SYNCHRONIZE
        if other:
            k.CloseHandle(other)
            running = True
    if running:
        print("[mirror] Den-Dev Live is already running - this copy closes.", flush=True)
        ctypes.windll.user32.MessageBoxW(None, "Den-Dev Live is already running.\n"
                                         "Look for its window on the taskbar.", "Den-Dev Live", 0x40)
        return
    App._once = once                                                  # keep the lock while running
    tcp_address = None
    if args.tcp:
        host, port = args.tcp.rsplit(":", 1)
        tcp_address = (host, int(port))
    App(tcp_address).run()


if __name__ == "__main__":
    main()
