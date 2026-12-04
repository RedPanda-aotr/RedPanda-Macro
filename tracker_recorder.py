"""
RedPanda Macro: tracker + macro recorder (customtkinter).

Setup:   python -m pip install customtkinter opencv-python mss numpy pydirectinput pynput pillow
         python -m pip install rapidocr-onnxruntime     (reads the item counts; optional)
Run:     python tracker_recorder.py

Hotkeys (global, changeable on the Settings page):
         F4 start   F5 pause/resume   F6 stop   F8 start/stop recording   F7 overlay
Images:  reward1.png ... reward6.png (counted + used as icons) and fail.png (counts a lost run).
         Take them with the Roblox window at the SAME size you record the macro at.
Macros:  recorded on the Macro page, each saved as macros/<name>.json. Import/Export shares them.
         Clicks are stored as a percentage of the Roblox window, so they land in the same
         place at other window sizes.
"""

import base64
import ctypes
import io
import json
import os
import re
import shutil
import statistics
import math
import struct
import sys
import threading
import time
import wave
import tkinter as tk
import urllib.request
import urllib.error
import webbrowser
from tkinter import filedialog, messagebox
from ctypes import wintypes
from queue import Queue, Empty

# Make the process DPI-aware BEFORE any window exists so coordinates are real pixels.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("redpanda.macro.app")
except Exception:
    pass

try:
    import winsound         # built into Windows
except ImportError:
    winsound = None
try:
    import pystray          # optional: only needed for "minimise to tray"
except Exception:
    pystray = None
import cv2
import mss
import numpy as np
import customtkinter as ctk

# Always work in the folder the program lives in, so the images, macros and settings are found
# even when Windows starts it from somewhere else (a shortcut, "Run as administrator").
try:
    os.chdir(os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False)
                                             else __file__)))
except Exception:
    pass
import pydirectinput
from PIL import Image

try:
    from pynput import keyboard as pk, mouse as pm
except Exception:
    pk = pm = None

# ---------------- Settings ----------------
APP_NAME = "RedPanda Macro"
VERSION = "v1.3"
HISTORY_FILE = "history.json"
MACRO_FILE = "macro.json"
SETTINGS_FILE = "settings.json"
MACROS_DIR = "macros"
# The macros that come with the program. They are tagged "RedPanda" in the macro lists, and asking to
# delete one shows a bigger warning. (They used to be saved as "<name> - REDPANDA".)
BUILTIN_MACROS = ("Female Raids", "Outskirts", "Outskirts Shiki", "No B.A Outskirts", "Colossal Raids")
BUILTIN_TAG = "RedPanda"


def is_builtin(name):
    return str(name or "").strip().lower() in {b.lower() for b in BUILTIN_MACROS}
IMAGES_DIR = "images"      # reward and result-screen pictures live here (the program folder works too)


def img_path(f):
    """Where a picture is: the images folder first, otherwise next to the program."""
    p = os.path.join(IMAGES_DIR, f)
    return p if os.path.exists(p) else f
MOVE_INTERVAL = 0.03   # seconds between recorded cursor-position samples
RAW_INTERVAL = 0.01    # seconds between recorded raw-movement samples
DISCORD_URL = "https://discord.gg/d4azeWZZhx"
RELAY_URL = "https://redpanda-relay.supremeredpanda17.workers.dev"   # e.g. https://redpanda-relay.yourname.workers.dev
DEFAULT_HOTKEYS = {"start": "f4", "pause": "f5", "stop": "f6", "record": "f8", "overlay": "f7"}
# keys that are never recorded, imported or played back
BLOCKED_KEYS = {"win", "winleft", "winright", "cmd", "cmd_l", "cmd_r", "apps"}
# keys that cannot be used as a hotkey
NO_HOTKEY = {"shift", "ctrl", "alt", "cmd", "alt_gr", "caps_lock", "num_lock", "scroll_lock"}
THRESHOLD = 0.85          # image match strictness (0-1)
LOW_THRESHOLD = 0.78      # borderline matches (0.78-0.85) count only if the icon + colour check pass
REARM = 2.0               # seconds an icon must be gone before it can be counted again
OCR_ENABLED = True        # read the number on each tile (needs rapidocr-onnxruntime)
LOOP_GAP = 1.5            # seconds to wait between macro runs
WINDOW_TITLE = "Roblox"   # title of the game window

REWARDS = [
    # Divine
    ("bodyfrag.png", "Body Fragment"), ("Offensefrag.png", "Offense Fragment"),
    ("Supportfrag.png", "Support Fragment"), ("Defensefrag.png", "Defense Fragment"),
    ("scarlet_blossom.png", "Scarlet Blossom"),
    ("attomic_armegeddon.png", "Atomic Armageddon"),
    # Serums
    ("colossal.png", "Colossal Serum"), ("beast.png", "Beast Serum"),
    ("female.png", "Female Serum"), ("armoured.png", "Armoured Serum"),
    ("attack.png", "Attack Serum"),
    #scars
    ("col_scars.png", "Colossal Scars"),
    ("fem_scars.png", "Female Scars"),
    #mythic vessels
    ("counter_guard.png", "Counter Guard"), ("brute_force.png", "Brute Force"),
    ("noxious_blood.png", "Noxious Blood"), ("voids_call.png", "Void's Call"),
    #mythics
    ("crystal_necklace.png", "Crystal Necklace"), ("scorched_cloak.png", "Scorched Cloak"),
    ("slime_pal.png", "Slime Pal"),
    ("hoodie.png", "Hoodie"),            # raids only (SOURCE), no alert (NO_ALERT)
    # shards
    ("colossal_shard.png", "Colossal Shard"), ("female_shard.png", "Female Shard"),
    #Legendary
    ("Grimmjow.png", "Grimmjow's Mask"),
    ("atomic.png", "Atomic Bomb"),
    ("fractured_surge.png", "Fractured Surge"),
    ("sweater.png", "Sweater"),          # raids only (SOURCE), no alert (NO_ALERT)
    #perks
    ("mythic_perk.png", "Mythical Perk"),
    ("leg_perk.png", "Legendary Perk"), ("epic_perk.png", "Epic Perk"),
    #goodies
    ("Scrolls.png", "Scrolls"),("key.png", "Emperor's Keys"), ("Gold.png", "Gold"), ("Exp.png", "Exp"), ("gems.png", "Gems"),
]
# How big each image is compared with the rest (measured on a real result screen), so an icon that
# was cropped bigger or smaller than the others is searched at the right size from the first drop
# instead of only after the program has learned it.
ICON_RATIO = {"fem_scars.png": 0.71,
              "epic_perk.png": 1.05, "key.png": 1.08, "Exp.png": 1.09}
# (Gold, atomic, colossal_shard, col_scars, leg_perk, mythic_perk, slime_pal, female_shard,
# fractured_surge, crystal_necklace and a few others were
# re-cut from real result tiles at their on-screen size, so they need no hint. Only images still
# cut at another size are listed here.)

# Result screens. Crop the big title text ("MISSION COMPLETED", "RAID COMPLETED", etc.).
# Add more files to either list if your game has several result screens.
WIN_IMAGES = ["win.png", "win2.png"]
FAIL_IMAGES = ["fail.png", "fail2.png"]

# Which kind of game each result image belongs to. A file name that contains "raid" or "mission"
# (raid_win.png, mission_fail.png...) is read from its name. A fail image that says only
# "FAILED" can't tell, so it is counted as the same kind as the last result seen.
RESULT_KIND = {"win.png": "mission", "win2.png": "raid"}


def result_kind(path):
    low = str(path).lower()
    if "raid" in low:
        return "raid"
    if "mission" in low:
        return "mission"
    return RESULT_KIND.get(path)


SUMMARY_CHOICES = [(5, "5 mins"), (10, "10 mins"), (15, "15 mins"), (30, "30 mins"), (45, "45 mins"),
                   (60, "1 hour"), (120, "2 hours"), (180, "3 hours"), (240, "4 hours"),
                   (300, "5 hours"), (360, "6 hours"), (1440, "24 hours")]

# Where each reward can drop, so the History odds use the right games:
# "raid" = only from raids, "mission" = only from missions, "both" = either.
SOURCE = {
    "Body Fragment": "both", "Offense Fragment": "both", "Support Fragment": "both",
    "Defense Fragment": "both", "Colossal Serum": "both", "Beast Serum": "both",
    "Female Serum": "both", "Armoured Serum": "both", "Attack Serum": "raid",
    "Armoured Shard": "raid", "Attack Shard": "raid", "Colossal Shard": "raid",
    "Female Shard": "raid", "Attack Scars": "raid", "Colossal Scars": "raid",
    "Female Scars": "raid", "Scrolls": "mission", "Slime Pal": "mission", "Grimmjow's Mask": "mission",
    "Midnight Mask": "both", "Mythical Perk": "both", "Legendary Perk": "both",
    "Epic Perk": "both", "Atomic Bomb": "raid", "Atomic Armageddon": "raid",
    "Balance": "raid", "Duality": "raid", "Fractured Surge": "raid", "Kitsune Mask": "mission",
    "Scarlet Blossom": "raid", "Crystal Necklace": "raid", "Hoodie": "raid",
    "Reiner Attire": "raid", "Scarf": "raid", "Scorched Cloak": "raid",
    "Warriors Medallion": "raid", "Emperor's Keys": "raid", "Counter Guard": "raid",
    "Brute Force": "raid", "Noxious Blood": "raid", "Void's Call": "raid", "Ring": "raid",
    "Mushroom Cloud": "raid", "Blazing Veil": "raid", "Superheated": "raid",
    "Primordial Devil": "raid", "Sweater": "raid", "Cloak": "raid", "Young Annie's Rain Poncho": "raid", "Lantern": "raid", "Herbal Magic": "raid", "Celestial": "raid", "Sleeping Mask": "raid", "Aspiring Warriors Attire": "raid", "Key": "raid", "Journal": "raid", "Hardened Blade": "raid", "Shogun's Helm": "mission", "Recon Visor": "mission",
    "Blue Lightning": "raid", "Young Annie's Attire": "raid",
}

# Rewards that only drop in one of the two raids. The first one of these seen in a session tells
# which raid that session is (a session plays one raid), and the History odds use that raid's games.
COLOSSAL_ONLY = {"colossal serum", "colossal scars", "scorched cloak", "colossal shard",
                 "atomic bomb", "atomic armageddon"}
FEMALE_ONLY = {"fractured surge", "female shard", "female scars", "crystal necklace",
               "female serum", "scarlet blossom"}


def raid_type_of_item(name):
    low = str(name).strip().lower()
    if low in COLOSSAL_ONLY:
        return "colossal"
    if low in FEMALE_ONLY:
        return "female"
    return None


def raid_type_of_macro(name):
    low = str(name or "").lower()
    if "colossal" in low:
        return "colossal"
    if "female" in low:
        return "female"
    return None


def session_raid_type(x):
    """'female' / 'colossal' / None for a saved session. A session that knows its raid says so;
    older ones are told apart by their rewards (a colossal-only reward means colossal, a
    female-only one means female). Old sessions with neither count as female raids."""
    kd = x.get("kinds", {})
    nr = kd.get("raid", {}).get("won", 0) + kd.get("raid", {}).get("lost", 0)
    if not nr:
        return None
    if x.get("raid_type") in ("female", "colossal"):
        return x["raid_type"]
    types = {raid_type_of_item(n) for n in x.get("items", {})} - {None}
    if len(types) == 1:
        return types.pop()
    if types:                       # both kinds of reward in one session: can't be sorted
        return None
    return None if "raid_type" in x else "female"


# Fallback steps, only used if no macro has been recorded.
STEPS = [
    ("Step one",   "Press 1 once",  "1", "once", 1.0),
    ("Step two",   "Press 2 once",  "2", "once", 1.0),
    ("Step three", "Spam E for 6s", "e", "spam", 6.0),
]

# Window icon (64px PNG, base64). Don't edit.
ICON_PNG_B64 = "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"

# ---------------- Colors ----------------
BG = "#05070d"
SIDE = "#080c16"
PANEL = "#0b1120"
PANEL2 = "#101933"
BORDER = "#1a2748"
ACCENT = "#3b82f6"
ACCENT_HI = "#60a5fa"
TEXT = "#e6edf7"
MUTED = "#7b8aa6"
GREEN = "#34d399"
RED = "#f87171"
YELLOW = "#facc15"
FONT = "Segoe UI"
# ----------------------------------------

pydirectinput.PAUSE = 0.0
pydirectinput.FAILSAFE = False

# ---------- Windows helpers ----------
user32 = ctypes.windll.user32
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD


def over_own_window(x, y):
    """Is the window really under this screen point one of this program's own?
    (Not just 'inside its rectangle': the game can be in front of it.)"""
    try:
        hwnd = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        if not hwnd:
            return False
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value == os.getpid()
    except Exception:
        return False
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]


def game_rect():
    """(left, top, width, height, found). Falls back to the primary monitor."""
    try:
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd and not user32.IsIconic(hwnd):
            rect = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rect))
            pt = wintypes.POINT(0, 0)
            user32.ClientToScreen(hwnd, ctypes.byref(pt))
            w, h = rect.right - rect.left, rect.bottom - rect.top
            if w > 100 and h > 100:
                return pt.x, pt.y, w, h, True
    except Exception:
        pass
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1), False


def focus_game():
    """Bring the Roblox window to the front so the keys we send go to it.
    Returns "front" (already there), "moved" (we brought it), "failed" or None (no window)."""
    try:
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if not hwnd:
            return None
        if user32.GetForegroundWindow() == hwnd:
            return "front"
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)          # restore it
        fg = user32.GetForegroundWindow()
        cur = ctypes.windll.kernel32.GetCurrentThreadId()
        other = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        if other and other != cur:              # lets Windows allow the switch
            user32.AttachThreadInput(cur, other, True)
        user32.SetForegroundWindow(hwnd)
        if other and other != cur:
            user32.AttachThreadInput(cur, other, False)
        time.sleep(0.2)
        return "moved" if user32.GetForegroundWindow() == hwnd else "failed"
    except Exception:
        return None


KEY_ALIASES = {"shift_l": "shift", "shift_r": "shift", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
               "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt"}


def key_name(key):
    ch = getattr(key, "char", None)
    if ch:
        return ch.lower() if ch.isprintable() else None
    name = getattr(key, "name", None)
    return KEY_ALIASES.get(name, name) if name else None


# ---------- mouse (works on any monitor) ----------
MOUSE_FLAGS = {("left", True): 0x0002, ("left", False): 0x0004,
               ("right", True): 0x0008, ("right", False): 0x0010,
               ("middle", True): 0x0020, ("middle", False): 0x0040}


def mouse_move(x, y):
    user32.SetCursorPos(int(x), int(y))


def mouse_button(button, down):
    user32.mouse_event(MOUSE_FLAGS.get((button, down), 0), 0, 0, 0, 0)


class _CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE), ("ptScreenPos", wintypes.POINT)]


def cursor_visible():
    """True when the game is showing the mouse pointer (menus, result screens); False while it
    hides it for camera control."""
    try:
        ci = _CURSORINFO()
        ci.cbSize = ctypes.sizeof(_CURSORINFO)
        return bool(user32.GetCursorInfo(ctypes.byref(ci))) and bool(ci.flags & 1)
    except Exception:
        return True


def cursor_pos():
    try:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y
    except Exception:
        return None


def mouse_move_rel(dx, dy):
    user32.mouse_event(0x0001, int(dx), int(dy), 0, 0)   # MOUSEEVENTF_MOVE


def start_raw_mouse(callback, on_error):
    """Listens to raw (relative) mouse movement in a background thread: callback(dx, dy).
    This sees every movement, including camera turns where the game hides the cursor."""
    def run():
        try:
            u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
            WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                         wintypes.WPARAM, wintypes.LPARAM)

            class WNDCLASSW(ctypes.Structure):
                _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                            ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                            ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                            ("lpszMenuName", wintypes.LPCWSTR),
                            ("lpszClassName", wintypes.LPCWSTR)]

            class RAWINPUTDEVICE(ctypes.Structure):
                _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                            ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]

            class RAWINPUTHEADER(ctypes.Structure):
                _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                            ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]

            class RAWMOUSE(ctypes.Structure):
                _fields_ = [("usFlags", wintypes.USHORT), ("ulButtons", wintypes.ULONG),
                            ("ulRawButtons", wintypes.ULONG), ("lLastX", wintypes.LONG),
                            ("lLastY", wintypes.LONG), ("ulExtraInformation", wintypes.ULONG)]

            class RAWINPUT(ctypes.Structure):
                _fields_ = [("header", RAWINPUTHEADER), ("mouse", RAWMOUSE)]

            u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                           wintypes.LPARAM]
            u32.DefWindowProcW.restype = ctypes.c_ssize_t
            u32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
            u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                            wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                            wintypes.HANDLE, wintypes.HINSTANCE, wintypes.LPVOID]
            u32.CreateWindowExW.restype = wintypes.HWND
            u32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE),
                                                    wintypes.UINT, wintypes.UINT]
            u32.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                            ctypes.POINTER(wintypes.UINT), wintypes.UINT]
            u32.GetRawInputData.restype = wintypes.UINT
            u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                        wintypes.UINT, wintypes.UINT]
            u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            k32.GetModuleHandleW.restype = wintypes.HINSTANCE

            def wndproc(hwnd, msg, wparam, lparam):
                try:
                    if msg == 0x00FF:   # WM_INPUT
                        size = wintypes.UINT(0)
                        hdr = ctypes.sizeof(RAWINPUTHEADER)
                        u32.GetRawInputData(lparam, 0x10000003, None, ctypes.byref(size), hdr)
                        if size.value:
                            buf = ctypes.create_string_buffer(max(size.value,
                                                                  ctypes.sizeof(RAWINPUT)))
                            got = u32.GetRawInputData(lparam, 0x10000003, buf,
                                                      ctypes.byref(size), hdr)
                            if got == size.value:
                                ri = ctypes.cast(buf, ctypes.POINTER(RAWINPUT)).contents
                                if ri.header.dwType == 0 and not (ri.mouse.usFlags & 1):
                                    if ri.mouse.lLastX or ri.mouse.lLastY:
                                        callback(ri.mouse.lLastX, ri.mouse.lLastY)
                except Exception:
                    pass
                return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

            proc = WNDPROC(wndproc)   # keep a reference so it isn't garbage collected
            hinst = k32.GetModuleHandleW(None)
            wc = WNDCLASSW()
            wc.lpfnWndProc, wc.hInstance = proc, hinst
            wc.lpszClassName = "RedPandaRawInput"
            u32.RegisterClassW(ctypes.byref(wc))
            hwnd = u32.CreateWindowExW(0, "RedPandaRawInput", "rp", 0, 0, 0, 0, 0,
                                       ctypes.c_void_p(-3), None, hinst, None)   # message-only
            if not hwnd:
                on_error("could not create the input window")
                return
            rid = RAWINPUTDEVICE(0x01, 0x02, 0x00000100, hwnd)   # mouse, receive in background
            if not u32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(rid)):
                on_error("could not register the mouse")
                return
            msg = wintypes.MSG()
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            on_error(str(e))

    threading.Thread(target=run, daemon=True).start()


# ---------- reading item counts ----------
_CONFUSED = str.maketrans({"I": "1", "l": "1", "|": "1", "i": "1", "O": "0", "o": "0",
                           "S": "5", "B": "8", "x": "", "X": "", "×": ""})


def parse_count(text):
    """Turn OCR text like '57,375', 'x2' or 'I' into an int. None if it isn't a number."""
    raw = text.strip().replace(" ", "")
    if not raw:
        return None
    if not any(c.isdigit() for c in raw) and len(raw) > 2:
        return None  # a word, not a count
    letters = [c for c in raw if c.isalpha() and c not in "xX"]
    if letters and any(c.isdigit() for c in raw):
        return None     # letters mixed into digits ("I2"): a guess, not a reading
    t = raw.translate(_CONFUSED).replace(",", "").replace(".", "")
    return int(t) if t.isdigit() and len(t) <= 12 else None


def glyph_holes(gray):
    """How many closed loops (like the one in a 9 or 6) the digit in this small grey crop has.
    The game's 3 has none, but the number reader often mistakes it for a 9."""
    try:
        h = gray.shape[0]
        if h < 6 or gray.shape[1] < 3:
            return None
        k = max(1.0, 120.0 / h)
        r = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        r = cv2.GaussianBlur(r, (0, 0), k * 0.35)
        _, bw = cv2.threshold(r, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        cs, hier = cv2.findContours(bw, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if not cs:
            return None
        total = 0
        for i, c in enumerate(cs):
            if hier[0][i][3] != -1:
                continue
            area = cv2.contourArea(c)
            if area < 150:
                continue
            total += sum(1 for j in range(len(cs))
                         if hier[0][j][3] == i and cv2.contourArea(cs[j]) > 0.02 * area)
        return total
    except Exception:
        return None


UNRECOGNISED_DIR = "unrecognised_tiles"
NUM_DIGITS = ("1", "2", "3", "4", "5")


def tile_sig(crop):
    """A tiny colour picture of a tile's icon (not the stack number in its corner), to tell
    whether a tile has been saved before."""
    hh, ww = crop.shape[:2]
    c = crop[int(0.1 * hh):int(0.72 * hh), int(0.1 * ww):int(0.9 * ww), :3]
    return cv2.resize(c, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)


def find_tiles(img, h):
    """The reward tiles (the framed squares) on a result screen: [(x, y, size)].
    The frames are bright, saturated borders, so a hollow square is matched against them. Tile
    size follows the window height; three sizes are tried and the best fit is used."""
    if img is None or img.size == 0:
        return []
    hsv = cv2.cvtColor(img[..., :3], cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 1] > 90) & (hsv[..., 2] > 150)).astype(np.float32)
    best, best_total = [], 0.0
    for mult in (0.92, 1.0, 1.08):
        ts = int(round(0.0674 * h * mult))
        if ts < 20 or m.shape[0] < ts or m.shape[1] < ts:
            continue
        t = max(2, int(round(ts * 0.03)))
        ring = np.zeros((ts, ts), np.float32)
        ring[:t, :] = 1
        ring[-t:, :] = 1
        ring[:, :t] = 1
        ring[:, -t:] = 1
        res = cv2.matchTemplate(m, ring / ring.sum(), cv2.TM_CCORR)
        found, total = [], 0.0
        for _ in range(40):
            _, mx, _, loc = cv2.minMaxLoc(res)
            if mx < 0.75:
                break
            found.append((loc[0], loc[1], ts))
            total += mx
            res[max(0, loc[1] - ts // 2):loc[1] + ts // 2,
                max(0, loc[0] - ts // 2):loc[0] + ts // 2] = 0
        if len(found) > len(best) or (len(found) == len(best) and found and total > best_total):
            best, best_total = found, total
    return best


def blank_rects(img, rects, left, top, pad=6):
    """Paint the given screen rectangles black in a screenshot taken at (left, top)."""
    H, W = img.shape[:2]
    for rx, ry, rw, rh in rects:
        x0, y0 = max(0, rx - left - pad), max(0, ry - top - pad)
        x1, y1 = min(W, rx - left + rw + pad), min(H, ry - top + rh + pad)
        if x1 > x0 and y1 > y0:
            img[y0:y1, x0:x1] = 0


def icon_hue(img):
    """Average hue of the bright, coloured pixels of an icon (None if it has none)."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m = (hsv[..., 1] > 70) & (hsv[..., 2] > 90)
    if int(m.sum()) < 12:
        return None
    ang = hsv[..., 0][m].astype(np.float32) * 2 * np.pi / 180
    return (np.degrees(np.arctan2(np.sin(ang).mean(), np.cos(ang).mean())) % 360) / 2


def hue_differs(a, b, tol=9):
    """True when two icons are clearly different colours (red vs orange, blue vs purple...)."""
    ha, hb = icon_hue(a), icon_hue(b)
    if ha is None or hb is None:
        return False
    d = abs(ha - hb)
    return min(d, 180 - d) > tol


MAX_COPIES = 8     # most tiles of the same item looked for on one result screen
MAX_STACK = 10     # a drop (not gold / exp / gems) bigger than this is taken as a misread


def icon_mask(tpl):
    """Which pixels of an icon image are the icon itself and not the tile background.
    Returns (mask, usable): usable is False when the image is nearly all background."""
    h, w = tpl.shape[:2]
    if h < 8 or w < 8:
        return None, False
    k = max(1, min(3, w // 8))
    edge = np.concatenate([tpl[:, :k], tpl[:, w - k:]], axis=1).astype(np.float32)
    bg = np.median(edge, axis=1)                       # the background colour of each row
    diff = np.abs(tpl.astype(np.float32) - bg[:, None, :]).max(axis=2)
    mask = diff > 16
    if int(mask.sum()) < 0.015 * h * w:
        return None, False
    return mask, True


def icon_agrees(tpl, mask, region):
    """After a template match: do the icon's own pixels really look the same on screen?
    (Stops a plain tile background from matching an icon that is mostly background.)"""
    if mask is None or region.shape != tpl.shape:
        return False
    d = np.abs(tpl.astype(np.int16) - region.astype(np.int16)).max(axis=2)
    return float(np.median(d[mask])) < 40


def tighten(tpl):
    """Crop an icon image down to the icon itself, so the tile background around it (which differs
    between the inventory, a mission and a raid) can't spoil the match.
    Returns (cropped image, its icon mask or None, (x0, y0, full width, full height))."""
    h, w = tpl.shape[:2]
    mk, usable = icon_mask(tpl)
    if not usable:
        return tpl, None, (0, 0, w, h)
    ys, xs = np.where(mk)
    y0, y1 = np.percentile(ys, [1, 99])
    x0, x1 = np.percentile(xs, [1, 99])
    pad = 3
    y0, y1 = max(0, int(y0) - pad), min(h, int(y1) + 1 + pad)
    x0, x1 = max(0, int(x0) - pad), min(w, int(x1) + 1 + pad)
    if y1 - y0 < 14 or x1 - x0 < 14:            # too little left to match on: keep the whole image
        return tpl, mk, (0, 0, w, h)
    return tpl[y0:y1, x0:x1], mk[y0:y1, x0:x1], (x0, y0, w, h)


# ---------- formatting ----------
def hms(sec):
    sec = int(sec)
    return f"{sec // 3600}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


def short_dur(sec):
    sec = int(sec)
    return f"{sec // 3600}h {(sec % 3600) // 60}m" if sec >= 3600 else f"{sec // 60}m {sec % 60}s"


def per_run(total, games):
    if total <= 0 or games <= 0:
        return "-"
    return f"{total / games:.1f}" if total >= games else f"1 in {round(games / total)}"


NO_ALERT = {"midnight mask", "epic perk", "grimmjow's mask", "legendary perk", "fractured surge",
            "duality", "balance", "atomic", "female shard", "armour shard", "attack shard",
            "kitsune", "reiner attire", "hoodie", "warriors medallion",
            "armoured shard", "kitsune mask", "atomic bomb", "emperor's keys",
            "ring", "mushroom cloud", "blazing veil", "superheated", "blue lightning",
            "young annie's attire", "young annie's rain poncho", "lantern", "herbal magic",
            "celestial", "sleeping mask", "aspiring warriors attire", "key", "sweater",
            "attack scars", "female scars", "colossal shard", "mythical perk",
            "cloak", "journal", "hardened blade", "shogun's helm", "recon visor"}   # tracked, but no DM option
ALERT_DEFAULT_ON = {"body fragment", "offense fragment", "support fragment",
                    "defense fragment", "colossal serum", "beast serum", "female serum",
                    "armoured serum", "attack serum", "scarlet blossom", "atomic armageddon",
                    "primordial devil"}   # DM alerts that start switched on
STUCK_FACTOR = 5                      # alert when no result for this many times the usual gap


def relay_send(payload, timeout=15):
    """Ask the relay server to DM you. Returns (ok, error text)."""
    if not RELAY_URL.startswith("https://"):
        return False, "relay URL not set in the program"
    try:
        req = urllib.request.Request(
            RELAY_URL, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "RedPandaMacro/1.3"})
        with urllib.request.urlopen(req, timeout=timeout):
            return True, ""
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("error", "")
        except Exception:
            msg = ""
        return False, f"{msg or 'HTTP ' + str(e.code)}"
    except Exception as e:
        return False, str(e)


# ---------- sounds (generated by the program, nothing to download) ----------
SOUND_DIR = "sounds"
# name: (kind, [(frequency Hz, length ms), ...])   (0 Hz = a short silence)
SOUNDS = {
    "click":     ("ui",    [(1300, 22)]),
    "nav":       ("ui",    [(980, 30)]),
    "on":        ("ui",    [(900, 28), (1250, 40)]),     # a switch turned on: rising
    "off":       ("ui",    [(1100, 28), (760, 40)]),     # a switch turned off: falling
    "start":     ("event", [(620, 90), (930, 140)]),
    "stop":      ("event", [(930, 90), (520, 150)]),
    "pause":     ("event", [(740, 110)]),
    "rec_start": ("event", [(880, 70), (0, 40), (880, 70)]),
    "rec_stop":  ("event", [(560, 160)]),
    "alert":     ("event", [(1000, 120), (0, 70), (1000, 120), (0, 70), (1000, 160)]),
}


def make_wav(path, notes, volume):
    """Write a small mono 16-bit wav of soft sine beeps."""
    rate = 22050
    frames = bytearray()
    for freq, ms in notes:
        n = int(rate * ms / 1000)
        for i in range(n):
            if freq <= 0:
                v = 0.0
            else:
                t = i / rate
                attack = min(1.0, i / (rate * 0.004))
                decay = math.exp(-3.5 * i / n)
                v = math.sin(2 * math.pi * freq * t) * attack * decay * volume * 0.6
            frames += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


TITLE_REARM = 10     # a result screen must be gone this many seconds before another counts
MIN_CLEAR = 30       # clears faster than this many seconds aren't counted for best / median
TITLE_MARGIN = 0.08  # a win and a fail title must differ by this much to count
TITLE_THRESH = 0.6   # match score for the big win / fail screen titles (edge based)
_NOISE = {}


def edge_map(gray):
    """Edges of a grey image. Matching edges ignores the background behind the title, and a
    tiny bit of noise stops flat black areas from giving fake perfect scores."""
    g = cv2.GaussianBlur(gray, (3, 3), 0)
    m = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    n = _NOISE.get(m.shape)
    if n is None:
        if len(_NOISE) > 8:
            _NOISE.clear()
        n = _NOISE[m.shape] = np.random.default_rng(0).random(m.shape).astype(np.float32)
    return m + n


def title_score(frame_edges, tpl_gray, factor):
    """Best match score of a title image at one size. frame_edges is at half resolution."""
    f = factor * 0.5
    size = (max(1, int(tpl_gray.shape[1] * f)), max(1, int(tpl_gray.shape[0] * f)))
    if size[0] < 12 or size[1] < 6 or size[0] > frame_edges.shape[1] or size[1] > frame_edges.shape[0]:
        return 0.0
    t = cv2.resize(tpl_gray, size, interpolation=cv2.INTER_AREA)
    r = cv2.matchTemplate(frame_edges, edge_map(t), cv2.TM_CCOEFF_NORMED)
    return float(cv2.minMaxLoc(r)[1])


CURRENCY_NAMES = {"gold", "exp", "xp", "experience", "gems", "gem"}


def is_currency(name):
    return str(name).strip().lower() in CURRENCY_NAMES


def short_num(n):
    """1000 -> 1k, 1,500,000 -> 1.5M"""
    n = int(n)
    for div, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "k")):
        if abs(n) >= div:
            v = n / div
            return (f"{v:.1f}".rstrip("0").rstrip(".") if v < 100 else f"{v:.0f}") + suffix
    return str(n)


def new_session():
    return {"start": None, "seconds": 0.0, "runs": 0, "won": 0, "lost": 0,
            "kinds": {"raid": {"won": 0, "lost": 0}, "mission": {"won": 0, "lost": 0}},
            "raid_type": None, "rt_locked": False,
            "items": [0] * len(REWARDS), "clears": []}


def monitor_work_area(x, y):
    """(left, top, right, bottom) of the usable area of the monitor that holds this screen point,
    or None. With two monitors the primary screen's size is the wrong limit for the other one."""
    try:
        class _MI(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MI)]
        hmon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)   # nearest monitor
        mi = _MI()
        mi.cbSize = ctypes.sizeof(_MI)
        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


class MacroPicker(ctk.CTkFrame):
    """A macro chooser that matches the rest of the app (the stock drop-down is a plain grey menu).
    Built-in macros carry a RedPanda tag. Works like CTkOptionMenu: set(), configure(values=...)."""

    def __init__(self, master, command=None, width=200, height=34, compact=False, sound=None):
        super().__init__(master, width=width, height=height, corner_radius=6 if compact else 10,
                         fg_color=PANEL2, border_width=1, border_color=BORDER)
        self.command, self.values, self.value, self.popup = command, [], "(none)", None
        self.sound = sound                          # played when the list is opened
        self.compact = compact
        self.pack_propagate(False)
        fnt = (FONT, 11 if compact else 13)
        lh = 18 if compact else 24
        self.chev = ctk.CTkLabel(self, text="⌄", font=(FONT, 14, "bold"), text_color=MUTED, width=18,
                                 height=lh)
        self.chev.pack(side="right", padx=(0, 8))
        self.badge = ctk.CTkLabel(self, text=BUILTIN_TAG, font=(FONT, 9, "bold"), height=16,
                                  corner_radius=8, fg_color="#172554", text_color=ACCENT_HI,
                                  width=54)
        self.name_lbl = ctk.CTkLabel(self, text="(none)", font=fnt, anchor="w", height=lh)
        self.name_lbl.pack(side="left", fill="x", expand=True, padx=(10 if not compact else 8, 4))
        for w in (self, self.chev, self.badge, self.name_lbl):
            w.bind("<Button-1>", self._toggle, add="+")
            w.bind("<Enter>", lambda e: self.configure(border_color=ACCENT), add="+")
            w.bind("<Leave>", lambda e: self.configure(border_color=BORDER), add="+")
        self.bind("<Destroy>", lambda e: self._close(), add="+")
        try:
            self.winfo_toplevel().bind("<Button-1>", self._outside, add="+")   # a click elsewhere closes the list
        except Exception:
            pass

    # --- same calls as CTkOptionMenu, so the rest of the program doesn't change ---
    def configure(self, **kw):
        if "values" in kw:
            self.values = list(kw.pop("values"))
        if kw:
            super().configure(**kw)

    def set(self, name):
        self.value = name
        self.name_lbl.configure(text=name)
        if is_builtin(name):
            self.badge.pack(side="right", padx=(0, 4), before=self.name_lbl)
        else:
            self.badge.pack_forget()

    def get(self):
        return self.value

    # --- the list ---
    def _toggle(self, _e=None):
        if self.sound:
            try:
                self.sound()
            except Exception:
                pass
        if self.popup:
            self._close()
        else:
            self._open()

    def _open(self):
        names = self.values or ["(none)"]
        top = tk.Toplevel(self)
        top.withdraw()
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.configure(bg=ACCENT)                    # a thin accent border around the list
        body = ctk.CTkFrame(top, fg_color=PANEL, corner_radius=0)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        width = max(self.winfo_width(), 270)
        holder = body
        if len(names) > 7:
            holder = ctk.CTkScrollableFrame(body, fg_color="transparent", width=width - 28,
                                            height=7 * 38)
            holder.pack(fill="both", expand=True, padx=2, pady=4)
        else:
            ctk.CTkFrame(body, fg_color="transparent", height=2).pack()
        for name in names:
            cur = name == self.value
            row = ctk.CTkButton(holder, text=("✓  " if cur else "     ") + name, anchor="w", height=34,
                                corner_radius=8, fg_color="transparent", hover_color=BORDER,
                                text_color=ACCENT_HI if cur else TEXT, font=(FONT, 13),
                                command=lambda n=name: self._pick(n))
            row.pack(fill="x", padx=6, pady=(0, 2))
            if is_builtin(name):
                tag = ctk.CTkLabel(row, text=BUILTIN_TAG, font=(FONT, 9, "bold"), height=16,
                                   corner_radius=8, fg_color="#172554", text_color=ACCENT_HI,
                                   width=54)
                tag.place(relx=1.0, x=-10, rely=0.5, anchor="e")
                tag.bind("<Button-1>", lambda e, n=name: self._pick(n))
        ctk.CTkFrame(body, fg_color="transparent", height=4).pack()
        top.update_idletasks()
        h = top.winfo_reqheight()
        x, y = self.winfo_rootx(), self.winfo_rooty() + self.winfo_height() + 4
        # keep the list on the monitor the picker is on (not the primary screen)
        area = (monitor_work_area(self.winfo_rootx(), self.winfo_rooty())
                or (0, 0, top.winfo_screenwidth(), top.winfo_screenheight()))
        left, top_edge, right, bottom = area
        x = max(left, min(x, right - width - 4))
        if y + h > bottom - 4:                       # no room below: open above
            y = max(top_edge, self.winfo_rooty() - h - 4)
        top.geometry(f"{width}x{h}+{x}+{y}")
        top.deiconify()
        top.lift()
        self.popup = top
        top.bind("<Escape>", lambda e: self._close())
        top.after(60, self._watch)

    def _watch(self):
        top = self.popup
        if not top:
            return
        try:
            top.focus_force()
            top.bind("<FocusOut>", lambda e: top.after(120, self._lost_focus), add="+")
        except Exception:
            pass

    def _lost_focus(self):
        top = self.popup
        try:
            if top and top.focus_displayof() is None:
                self._close()
        except Exception:
            self._close()

    def _outside(self, e):
        top = self.popup
        if not top:
            return
        if e.widget is self or str(e.widget).startswith(str(self) + "."):
            return                                   # the picker's own click toggles it
        self._close()

    def _pick(self, name):
        if self.command:
            self.command(name)
        self.after(130, self._close)                # after the button's click animation

    def _close(self):
        top, self.popup = self.popup, None
        if top:
            try:
                top.destroy()
            except Exception:
                pass


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.settings = self.load_settings()
        self.apply_settings()
        self.hot = self.build_hot()
        self.numkey_map = self.build_numkeys()
        self.capturing = None
        self.title(APP_NAME)
        self.apply_icon()
        self.geometry("1040x700")
        self.minsize(980, 660)
        self.configure(fg_color=BG)
        self.attributes("-topmost", bool(self.settings.get("always_on_top", False)))

        self.state_name = "idle"
        self.stop_flag = threading.Event()
        self.pause_flag = threading.Event()
        self.log_q = Queue()
        self.cmd_q = Queue()
        self.step_title, self.step_detail = "Idle", self.idle_text()
        self.step_count_text = ""
        self.clock_text = ""            # "0:42 / 2:10" while a macro plays (shown beside the bar)
        self.progress_val = 0.0
        self.raid_time = 0.0
        self.last_tick = time.time()
        self.chart_sig = None

        self.recording = False
        self.rec_events = []
        self.rec_t0 = 0.0
        self.rec_held = set()
        self.rec_mouse_held = set()
        self.win_rect = (0, 0, 0, 0)
        self.start_pending = False
        self.countdown_end = 0.0
        self.record_pending = False       # counting down to a recording
        self.rec_countdown_end = 0.0
        self.banner, self.banner_kind = None, None
        self.overlay = None
        self.mask_rects = []     # this program's own windows on screen (not searched for icons)
        self.page = "dash"
        self.ui_cache = {}
        self.last_prog = None
        self.ring_sig = None
        self.hist_sig = None
        self.hist_limit = 30
        self.last_sound = 0.0
        self.closing = False
        self.tray_icon = None
        self.since_result = 0.0
        self.gaps = []
        self.stuck_sent = False
        self.hourly_sent = 0        # hourly Discord summaries sent so far this session
        self.rel_acc = [0, 0, 0.0]

        self.history = self.load_history()
        self.macro_name = None
        self.macro = None
        self.load_active_macro()
        self.det = self.load_det()
        self.test_text = ""
        self.ocr = None
        self.ocr_failed = False
        self.s = new_session()
        self.icons = self.load_icons(40)
        self.icons_small = self.load_icons(22)
        self.icons_mid = self.load_icons(30)

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.build_sidebar()
        self.dash = ctk.CTkFrame(self, fg_color="transparent")
        self.hist = ctk.CTkFrame(self, fg_color="transparent")
        self.macro_page = ctk.CTkFrame(self, fg_color="transparent")
        self.settings_page = ctk.CTkFrame(self, fg_color="transparent")
        self.build_dashboard()
        self.build_history_shell()
        self.build_macro_page()
        self.build_settings_page()
        self.refresh_macro_ui()
        self.refresh_hotkey_labels()
        self.show("dash")

        self.start_listeners()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<Unmap>", self.on_unmap)
        self.bind_all("<ButtonRelease-1>", self.on_any_click, add="+")
        self.after(50, self.poll_cmds)
        self.after(250, self.refresh)

    # ================= helpers =================
    def card(self, parent, **kw):
        return ctk.CTkFrame(parent, fg_color=PANEL, border_width=1,
                            border_color=BORDER, corner_radius=14, **kw)

    def apply_icon(self):
        try:
            img = tk.PhotoImage(data=ICON_PNG_B64)
            self._icon_img = img
            self._iconbitmap_method_called = True  # stop customtkinter swapping in its own icon
            self.iconphoto(True, img)
            self.after(300, lambda: self.iconphoto(True, self._icon_img))
        except Exception:
            pass

    def load_icons(self, px):
        icons = []
        for path, _ in REWARDS:
            img = None
            if os.path.exists(img_path(path)):
                try:
                    im = Image.open(img_path(path)).convert("RGBA")
                    im.thumbnail((px, px))
                    img = ctk.CTkImage(light_image=im, dark_image=im, size=im.size)
                except Exception:
                    img = None
            icons.append(img)
        return icons

    def log(self, msg):
        self.log_q.put(f"{time.strftime('%H:%M:%S')}  {msg}")

    # ================= sidebar / navigation =================
    def build_sidebar(self):
        side = ctk.CTkFrame(self, fg_color=SIDE, corner_radius=0, width=180)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        ctk.CTkLabel(side, text=APP_NAME, font=(FONT, 22, "bold"), text_color=ACCENT_HI,
                     wraplength=140, justify="left").pack(anchor="w", padx=22, pady=(26, 0))
        ctk.CTkLabel(side, text=VERSION, font=(FONT, 11),
                     text_color=MUTED).pack(anchor="w", padx=22, pady=(0, 24))
        self.nav = {}
        for key, label in (("dash", "Dashboard"), ("macro", "Macro"), ("hist", "History"),
                           ("settings", "Settings")):
            b = ctk.CTkButton(side, text=label, anchor="w", height=38, corner_radius=10,
                              fg_color="transparent", hover_color=PANEL2,
                              text_color=TEXT, font=(FONT, 14),
                              command=lambda k=key: self.nav_click(k))
            b.pack(fill="x", padx=12, pady=3)
            self.nav[key] = b
        ctk.CTkButton(side, text="Discord", height=30, corner_radius=8, fg_color="#5865F2",
                      hover_color="#4752c4", text_color="white", font=(FONT, 12, "bold"),
                      command=lambda: webbrowser.open(DISCORD_URL)).pack(
            side="bottom", fill="x", padx=14, pady=(0, 6))

    def layout_cells(self, cells, ids, cols, pad, hint):
        """Show only the given tiles, packed from the top left, so the card stays compact."""
        for w in cells.values():
            w.grid_forget()
        hint.grid_forget()
        for pos, i in enumerate(ids):
            cells[i].grid(row=pos // cols, column=pos % cols, padx=pad, pady=pad, sticky="nsew")
        if not ids:
            hint.grid(row=0, column=0, columnspan=cols, pady=10)

    def toggle_hist_empty(self):
        self.settings["hist_show_empty"] = bool(self.hist_empty_var.get())
        self.save_settings()
        self.hist_sig = None
        self.render_history()

    def nav_click(self, name):
        self.play("nav")            # before the page is built, so heavy drawing can't delay it
        self.show(name)

    def show(self, name):
        """Switch page: clear the old one, let that paint (a brief blank), then draw the new."""
        job = getattr(self, "show_job", None)
        if job:
            self.after_cancel(job)
            self.show_job = None
        frame = {"dash": self.dash, "hist": self.hist, "macro": self.macro_page,
                 "settings": self.settings_page}[name]
        if name == self.page and frame.winfo_ismapped():
            return
        for f in (self.dash, self.hist, self.macro_page, self.settings_page):
            f.grid_forget()
        for k, b in self.nav.items():
            b.configure(fg_color=PANEL2 if k == name else "transparent",
                        text_color=ACCENT_HI if k == name else TEXT)
        self.page = name
        self.update_idletasks()     # paint the empty window now, so old and new never overlap
        self.show_job = self.after(35, lambda: self.finish_show(name, frame))

    def finish_show(self, name, frame):
        self.show_job = None
        frame.grid(row=0, column=1, sticky="nsew", padx=18, pady=16)
        self.update_idletasks()
        if name == "hist":
            self.render_history()
        elif name == "dash":
            self.chart_sig = None
            self.update_ui()
        elif name == "macro":
            self.update_ui()

    # ================= dashboard =================
    def build_dashboard(self):
        d = self.dash
        d.grid_columnconfigure(0, weight=1)
        d.grid_rowconfigure(4, weight=1)

        top = ctk.CTkFrame(d, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(top, text="Dashboard", font=(FONT, 22, "bold")).pack(side="left")
        self.chip = ctk.CTkLabel(top, text="Idle", font=(FONT, 12, "bold"), width=84,
                                 height=26, corner_radius=13, fg_color=PANEL2, text_color=MUTED)
        self.chip.pack(side="left", padx=14)
        self.stop_btn = ctk.CTkButton(top, text="Stop", width=86, height=34, corner_radius=10,
                                      fg_color=PANEL2, hover_color="#3b1d2a", text_color=RED,
                                      command=self.stop)
        self.stop_btn.pack(side="right")
        self.pause_btn = ctk.CTkButton(top, text="Pause", width=100, height=34,
                                       corner_radius=10, fg_color=PANEL2, hover_color=BORDER,
                                       command=self.toggle_pause)
        self.pause_btn.pack(side="right", padx=8)
        self.start_btn = ctk.CTkButton(top, text="Start", width=92, height=34, corner_radius=10,
                                       fg_color=ACCENT, hover_color="#2563eb",
                                       command=self.start)
        self.start_btn.pack(side="right")
        self.overlay_btn = ctk.CTkButton(top, text="Overlay", width=96, height=34,
                                         corner_radius=10, fg_color=PANEL2, hover_color=BORDER,
                                         command=self.toggle_overlay)
        self.overlay_btn.pack(side="right", padx=(0, 8))
        self.dash_macro_menu = MacroPicker(top, command=self.select_macro, width=230, height=34,
                                           sound=lambda: self.play("click"))
        self.dash_macro_menu.pack(side="right", padx=(0, 10))

        sc = self.card(d)
        sc.grid(row=1, column=0, sticky="ew", pady=(12, 8))
        row = ctk.CTkFrame(sc, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(12, 6))
        self.step_label = ctk.CTkLabel(row, text="", font=(FONT, 15, "bold"))
        self.step_label.pack(side="left")
        self.step_count = ctk.CTkLabel(row, text="", font=(FONT, 12), text_color=MUTED)
        self.step_count.pack(side="right")
        self.step_sub = ctk.CTkLabel(sc, text="", font=(FONT, 12), text_color=MUTED, anchor="w")
        self.step_sub.pack(fill="x", padx=18)
        self.progress = ctk.CTkProgressBar(sc, height=6, progress_color=ACCENT, fg_color=PANEL2)
        self.progress.set(0)
        self.progress.pack(fill="x", padx=18, pady=(8, 14))

        tiles = ctk.CTkFrame(d, fg_color="transparent")
        tiles.grid(row=2, column=0, sticky="ew", pady=4)
        for i in range(3):
            tiles.grid_columnconfigure(i, weight=1, uniform="t")

        ring_card = self.card(tiles)
        ring_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.ring = tk.Canvas(ring_card, width=96, height=96, bg=PANEL, highlightthickness=0)
        self.ring.pack(side="left", padx=16, pady=14)
        rt = ctk.CTkFrame(ring_card, fg_color="transparent")
        rt.pack(side="left")
        ctk.CTkLabel(rt, text="Win rate", font=(FONT, 12), text_color=MUTED).pack(anchor="w")
        self.won_lost = ctk.CTkLabel(rt, text="0 won / 0 lost", font=(FONT, 14, "bold"))
        self.won_lost.pack(anchor="w")

        runs_card = self.card(tiles)
        runs_card.grid(row=0, column=1, sticky="nsew", padx=6)
        ctk.CTkLabel(runs_card, text="Runs", font=(FONT, 12),
                     text_color=MUTED).pack(anchor="w", padx=18, pady=(14, 0))
        self.runs_big = ctk.CTkLabel(runs_card, text="0", font=(FONT, 38, "bold"),
                                     text_color=ACCENT_HI)
        self.runs_big.pack(anchor="w", padx=18)
        self.rate_label = ctk.CTkLabel(runs_card, text="0.0 per hour", font=(FONT, 12),
                                       text_color=MUTED)
        self.rate_label.pack(anchor="w", padx=18, pady=(0, 14))

        time_card = self.card(tiles)
        time_card.grid(row=0, column=2, sticky="nsew", padx=(6, 0))
        ctk.CTkLabel(time_card, text="Session time", font=(FONT, 12),
                     text_color=MUTED).pack(anchor="w", padx=18, pady=(14, 0))
        self.time_big = ctk.CTkLabel(time_card, text="0:00:00", font=(FONT, 30, "bold"))
        self.time_big.pack(anchor="w", padx=18)
        self.raid_label = ctk.CTkLabel(time_card, text="Current run 0:00", font=(FONT, 12),
                                       text_color=MUTED)
        self.raid_label.pack(anchor="w", padx=18, pady=(0, 14))

        rc = self.card(d)
        rc.grid(row=3, column=0, sticky="ew", pady=8)
        rh = ctk.CTkFrame(rc, fg_color="transparent")
        rh.pack(fill="x", padx=18, pady=(12, 6))
        ctk.CTkLabel(rh, text="Rewards", font=(FONT, 14, "bold")).pack(side="left")
        ctk.CTkLabel(rh, text="this session", font=(FONT, 11),
                     text_color=MUTED).pack(side="left", padx=8)
        self.currency_labels = []      # (reward index, number label) for gold / exp
        for i in reversed([i for i, (_, n) in enumerate(REWARDS) if is_currency(n)]):
            unit = ctk.CTkLabel(rh, text=REWARDS[i][1].lower(), font=(FONT, 11),
                                text_color=MUTED)
            unit.pack(side="right", padx=(4, 0))
            num = ctk.CTkLabel(rh, text="0", font=(FONT, 16, "bold"), text_color=ACCENT_HI)
            num.pack(side="right", padx=(14, 0))
            self.currency_labels.append((i, num))
        grid = ctk.CTkFrame(rc, fg_color="transparent")
        grid.pack(fill="x", padx=12, pady=(0, 12))
        self.reward_labels = []
        tile_ids = [i for i, (_, n) in enumerate(REWARDS) if not is_currency(n)]
        self.tile_ids, self.tile_cells, self.tile_sig = tile_ids, {}, None
        self.tile_grid = grid
        COLS = 4
        for col in range(COLS):
            grid.grid_columnconfigure(col, weight=1, uniform="r")
        self.tile_hint = ctk.CTkLabel(grid, text="Rewards will show up here as you get them.",
                                      font=(FONT, 12), text_color=MUTED)
        for pos, i in enumerate(tile_ids):
            name = REWARDS[i][1]
            t = ctk.CTkFrame(grid, fg_color=PANEL2, corner_radius=10)
            self.tile_cells[i] = t
            if self.icons_mid[i]:
                ctk.CTkLabel(t, text="", image=self.icons_mid[i]).pack(side="left", padx=(10, 6),
                                                                       pady=8)
            else:
                ctk.CTkLabel(t, text="◆", font=(FONT, 18), text_color=ACCENT).pack(
                    side="left", padx=(12, 8), pady=8)
            info = ctk.CTkFrame(t, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=(0, 8), pady=6)
            lab = ctk.CTkLabel(info, text="0", font=(FONT, 17, "bold"), text_color=MUTED,
                               anchor="w")
            lab.pack(anchor="w")
            ctk.CTkLabel(info, text=name, font=(FONT, 10), text_color=MUTED, anchor="w").pack(
                anchor="w")
            self.reward_labels.append((i, lab))

        bottom = ctk.CTkFrame(d, fg_color="transparent")
        bottom.grid(row=4, column=0, sticky="nsew")
        bottom.grid_columnconfigure(0, weight=3, uniform="b")
        bottom.grid_columnconfigure(1, weight=2, uniform="b")
        bottom.grid_rowconfigure(0, weight=1)

        cc = self.card(bottom)
        cc.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ch = ctk.CTkFrame(cc, fg_color="transparent")
        ch.pack(fill="x", padx=18, pady=(12, 0))
        ctk.CTkLabel(ch, text="Run times", font=(FONT, 14, "bold")).pack(side="left")
        self.median_label = ctk.CTkLabel(ch, text="", font=(FONT, 12), text_color=MUTED)
        self.median_label.pack(side="right")
        self.chart = tk.Canvas(cc, bg=PANEL, highlightthickness=0, height=140)
        self.chart.pack(fill="both", expand=True, padx=10, pady=(4, 10))

        lc = self.card(bottom)
        lc.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ctk.CTkLabel(lc, text="Activity", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(12, 4))
        self.log_box = ctk.CTkTextbox(lc, fg_color=PANEL2, corner_radius=10,
                                      font=("Consolas", 11), text_color=TEXT, height=120)
        self.log_box.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.log_box.configure(state="disabled")

    # ================= macro page =================
    def build_macro_page(self):
        m = self.macro_page
        m.grid_columnconfigure(0, weight=1)
        m.grid_rowconfigure(2, weight=1)
        ctk.CTkLabel(m, text="Macro", font=(FONT, 22, "bold")).grid(row=0, column=0, sticky="w")

        rc = self.card(m)
        rc.grid(row=1, column=0, sticky="ew", pady=(12, 8))
        ctk.CTkLabel(rc, text="Macros", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(14, 2))
        sel = ctk.CTkFrame(rc, fg_color="transparent")
        sel.pack(fill="x", padx=18, pady=(2, 4))
        self.macro_menu = MacroPicker(sel, command=self.select_macro, width=260, height=34,
                                      sound=lambda: self.play("click"))
        self.macro_menu.pack(side="left")
        for text, cmd in (("Import", self.import_macros), ("Export", self.export_macro),
                          ("Rename", self.rename_macro)):
            ctk.CTkButton(sel, text=text, width=84, height=34, corner_radius=10,
                          fg_color=PANEL2, hover_color=BORDER, command=cmd).pack(
                side="left", padx=(8, 0))
        ctk.CTkButton(sel, text="Delete", width=84, height=34, corner_radius=10,
                      fg_color=PANEL2, hover_color="#3b1d2a", text_color=RED,
                      command=self.delete_macro).pack(side="left", padx=(8, 0))
        self.rec_help = ctk.CTkLabel(rc, justify="left", anchor="w", text_color=MUTED,
                                     font=(FONT, 12), wraplength=700, text="")
        self.rec_help.pack(anchor="w", padx=18, pady=(8, 0))
        btns = ctk.CTkFrame(rc, fg_color="transparent")
        btns.pack(fill="x", padx=18, pady=12)
        self.rec_btn = ctk.CTkButton(btns, text="Record", width=150, height=36,
                                     corner_radius=10, fg_color=ACCENT, hover_color="#2563eb",
                                     command=self.toggle_record)
        self.rec_btn.pack(side="left")
        ctk.CTkButton(btns, text="Test detection", width=120, height=36, corner_radius=10,
                      fg_color=PANEL2, hover_color=BORDER,
                      command=self.test_detection).pack(side="left", padx=10)
        self.rec_status = ctk.CTkLabel(btns, text="", font=(FONT, 12), text_color=MUTED)
        self.rec_status.pack(side="left", padx=10)

        info = ctk.CTkFrame(rc, fg_color="transparent")
        info.pack(fill="x", padx=18, pady=(0, 14))
        self.macro_info = ctk.CTkLabel(info, text="", font=(FONT, 12), anchor="w")
        self.macro_info.pack(anchor="w")
        self.window_info = ctk.CTkLabel(info, text="", font=(FONT, 12), text_color=MUTED,
                                        anchor="w")
        self.window_info.pack(anchor="w")
        # Test detection results: a fixed-height box you can scroll (hidden until there is text)
        self.test_box = ctk.CTkTextbox(info, height=230, fg_color=PANEL2, corner_radius=10,
                                       font=(FONT, 12), text_color=ACCENT_HI, wrap="word")
        self.test_box.configure(state="disabled")
        self.test_shown = None

        pc = self.card(m)
        pc.grid(row=2, column=0, sticky="nsew", pady=(0, 0))
        ctk.CTkLabel(pc, text="Recorded events", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(12, 4))
        self.macro_box = ctk.CTkTextbox(pc, fg_color=PANEL2, corner_radius=10,
                                        font=("Consolas", 11), text_color=TEXT)
        self.macro_box.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.fill_macro_box()

    def fill_macro_box(self):
        self.macro_box.configure(state="normal")
        self.macro_box.delete("1.0", "end")
        if not (self.macro and self.macro["events"]):
            self.macro_box.insert("end", "No macro recorded yet.\n")
        else:
            for ev in self.macro["events"][:600]:
                if ev["type"].startswith("key"):
                    detail = ev["key"]
                elif ev["type"] == "mouse_rel":
                    detail = f"move by {ev['dx']}, {ev['dy']}"
                elif ev["type"] == "mouse_move":
                    detail = f"move to {ev['x'] * 100:.1f}%, {ev['y'] * 100:.1f}%"
                elif ev["type"] == "click_image":
                    detail = f"find {' / '.join(i[0] for i in ev['images'])} and click it x{ev['clicks']}"
                else:
                    detail = f"{ev['button']} at {ev['x'] * 100:.1f}%, {ev['y'] * 100:.1f}%"
                self.macro_box.insert("end", f"{ev['t']:7.2f}s  {ev['type']:<11} {detail}\n")
            if len(self.macro["events"]) > 600:
                self.macro_box.insert("end", "...\n")
        self.macro_box.configure(state="disabled")

    # ================= macro storage =================
    def load_settings(self):
        d = {}
        try:
            with open(SETTINGS_FILE) as f:
                d = json.load(f)
            if not isinstance(d, dict):
                d = {}
        except Exception:
            d = {}
        hk = d.get("hotkeys") if isinstance(d.get("hotkeys"), dict) else {}
        d["hotkeys"] = {k: (hk[k] if isinstance(hk.get(k), str) and hk.get(k) else v)
                        for k, v in DEFAULT_HOTKEYS.items()}
        if len(set(d["hotkeys"].values())) < len(d["hotkeys"]):   # duplicates: start over
            d["hotkeys"] = dict(DEFAULT_HOTKEYS)
        return d

    def save_settings(self):
        try:
            with open(SETTINGS_FILE, "w") as f:
                json.dump(self.settings, f, indent=1)
        except Exception as e:
            self.log(f"Could not save settings: {e}")

    def apply_settings(self):
        global WINDOW_TITLE, LOOP_GAP
        g = self.settings.get("game", {})
        if not isinstance(g, dict):
            return
        title = g.get("window_title")
        if isinstance(title, str) and title.strip():
            WINDOW_TITLE = title.strip()
        try:
            LOOP_GAP = min(60.0, max(0.0, float(g.get("loop_gap", LOOP_GAP))))
        except (TypeError, ValueError):
            pass

    def load_det(self):
        d = self.settings.get("detect", {})
        try:
            out = {"scale": float(d.get("scale", 1.0)), "ref_h": d.get("ref_h")}
            if d.get("title_scale"):
                out["title_scale"] = float(d["title_scale"])
                out["title_ref_h"] = d.get("title_ref_h")
            if isinstance(d.get("by_h"), dict):
                out["by_h"] = {str(k): float(v) for k, v in d["by_h"].items()}
            if isinstance(d.get("icons"), dict):
                icons = {}
                for p, m in d["icons"].items():
                    if not isinstance(m, dict):
                        continue
                    for k, v in m.items():
                        try:
                            ref = out["scale"] * float(k) / float(out["ref_h"] or k)
                            if 0.7 <= float(v) / ref <= 1.4:    # drops sizes saved from a lookalike
                                icons.setdefault(str(p), {})[str(k)] = float(v)
                        except (TypeError, ValueError, ZeroDivisionError):
                            pass
                out["icons"] = icons
            if isinstance(d.get("wide"), dict):      # sizes far from the rest, saved only on a near-perfect match
                wide = {}
                for p, m in d["wide"].items():
                    if not isinstance(m, dict):
                        continue
                    for k, v in m.items():
                        try:
                            if 0.2 <= float(v) <= 3.0:
                                wide.setdefault(str(p), {})[str(k)] = float(v)
                        except (TypeError, ValueError):
                            pass
                out["wide"] = wide
            return out
        except Exception:
            return {"scale": 1.0, "ref_h": None}

    # ---------- hotkeys ----------
    def hk(self, action):
        return self.settings["hotkeys"][action].upper()

    def build_hot(self):
        return {v: k for k, v in self.settings["hotkeys"].items()}

    def idle_text(self):
        name = getattr(self, "macro_name", None)
        extra = f"   |   Macro: {name}" if name else "   |   No macro yet: record or import one"
        return f"Press Start ({self.hk('start')}) to begin{extra}"

    def refresh_hotkey_labels(self):
        self.start_btn.configure(text=f"Start  {self.hk('start')}")
        self.pause_btn.configure(text=f"Pause  {self.hk('pause')}")
        self.stop_btn.configure(text=f"Stop  {self.hk('stop')}")
        self.overlay_btn.configure(text=f"Overlay  {self.hk('overlay')}")
        rk = self.hk("record")
        self.rec_btn.configure(text=f"Stop recording  {rk}" if self.recording else
                               f"Cancel  {rk}" if self.record_pending else f"Record  {rk}")
        self.rec_help.configure(
            text=f"To record: press {rk} (or the button), switch to Roblox, do your macro by hand, "
                 f"then press {rk} again. Every recording is saved as its own macro.\n"
                 "Clicks and mouse movement are stored as a % of the Roblox window, so they work at other sizes. "
                 "Only import macros from people you trust, and read the events list before "
                 "running one.")
        for action, btn in self.hk_buttons.items():
            btn.configure(text=self.hk(action), fg_color=PANEL2)
        if self.state_name == "idle":
            self.step_detail = self.idle_text()

    def begin_capture(self, action):
        if self.recording:
            return
        self.capturing = action
        self.hk_buttons[action].configure(text="Press a key...", fg_color=ACCENT)
        self.hk_msg.configure(text="")

    # ---------- number keys (keyboards where 1-5 type other characters, like French AZERTY) ----------
    def build_numkeys(self):
        """{character the key types: digit it stands for}, from Settings > Game > Number keys."""
        out = {}
        nk = self.settings.get("number_keys")
        if isinstance(nk, dict):
            for digit, ch in nk.items():
                if digit in NUM_DIGITS and isinstance(ch, str) and ch and ch != digit:
                    out[ch.lower()] = digit
        return out

    def fix_key(self, name):
        """Recorded and played keys are always stored as the digit (1-5), so a macro works on any
        keyboard layout."""
        return self.numkey_map.get(name, name)

    def begin_num_capture(self, digit):
        if self.recording:
            return
        self.capturing = f"num:{digit}"
        self.num_btns[digit].configure(text="?", fg_color=ACCENT)
        self.num_msg.configure(text="")

    def refresh_num_buttons(self):
        cur = self.settings.get("number_keys") if isinstance(self.settings.get("number_keys"), dict) else {}
        for d, b in self.num_btns.items():
            b.configure(text=str(cur.get(d) or d).upper(), fg_color=PANEL2)

    def finish_num_capture(self, digit, name):
        nk = self.settings.get("number_keys")
        nk = dict(nk) if isinstance(nk, dict) else {}
        if name == "esc":
            msg = "Cancelled."
        elif not name or len(name) != 1:
            msg = "Press the key itself (a letter, number or symbol)."
        elif name in {v for k, v in nk.items() if k != digit}:
            msg = f"{name} is already used for another number."
        elif name in self.hot:
            msg = "That key is a shortcut."
        else:
            if name == digit:
                nk.pop(digit, None)
            else:
                nk[digit] = name
            self.settings["number_keys"] = nk
            self.numkey_map = self.build_numkeys()
            self.save_settings()
            msg = f"Number {digit} is the {name} key."
        self.refresh_num_buttons()
        self.num_msg.configure(text=msg)

    def reset_numkeys(self):
        self.capturing = None
        self.settings.pop("number_keys", None)
        self.numkey_map = {}
        self.save_settings()
        self.refresh_num_buttons()
        self.num_msg.configure(text="Back to the normal number keys.")

    def finish_capture(self, name):
        action = self.capturing
        self.capturing = None
        if not action:
            return
        if str(action).startswith("num:"):
            self.finish_num_capture(action[4:], name)
            return
        if name == "esc":
            msg = "Cancelled."
        elif not name or name in NO_HOTKEY:
            msg = "That key can't be used. Try an F-key."
        elif self.hot.get(name) and self.hot[name] != action:
            msg = f"{name.upper()} is already used for another button."
        else:
            self.settings["hotkeys"][action] = name
            self.hot = self.build_hot()
            self.save_settings()
            msg = f"Saved: {name.upper()}"
        self.refresh_hotkey_labels()
        self.hk_msg.configure(text=msg)

    def reset_hotkeys(self):
        self.capturing = None
        self.settings["hotkeys"] = dict(DEFAULT_HOTKEYS)
        self.hot = self.build_hot()
        self.save_settings()
        self.refresh_hotkey_labels()
        self.hk_msg.configure(text="Reset to defaults.")

    # ---------- settings page ----------
    def build_settings_page(self):
        p = self.settings_page
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(p, text="Settings", font=(FONT, 22, "bold")).grid(row=0, column=0, sticky="w")
        # Settings are split into short tabs: no scrolling, so it stays fast and smooth
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=1)
        tab_names = ["Hotkeys", "Game", "Discord", "App", "Sounds", "More"]
        self.set_pages = {}
        for n in tab_names:
            f = ctk.CTkFrame(body, fg_color="transparent")
            f.grid_columnconfigure(0, weight=1)
            self.set_pages[n] = f

        tab_btns = {}

        def show_set_tab(name):
            for n, f in self.set_pages.items():
                f.grid_remove()
            self.set_pages[name].grid(row=1, column=0, sticky="nsew")
            for n, b in tab_btns.items():
                on = n == name
                b.configure(fg_color=PANEL2 if on else "transparent",
                            text_color=ACCENT_HI if on else MUTED)

        tab_row = ctk.CTkFrame(body, fg_color="transparent")
        tab_row.grid(row=0, column=0, sticky="w", pady=(0, 10), padx=2)
        for n in tab_names:
            b = ctk.CTkButton(tab_row, text=n, width=78, height=32, corner_radius=10,
                              fg_color="transparent", hover_color=PANEL2, text_color=MUTED,
                              font=(FONT, 13), command=lambda n=n: show_set_tab(n))
            b.pack(side="left", padx=(0, 4))
            tab_btns[n] = b
        show_set_tab("Hotkeys")

        hc = self.card(self.set_pages["Hotkeys"])
        hc.grid(row=0, column=0, sticky="ew", pady=(0, 10), padx=4)
        ctk.CTkLabel(hc, text="Hotkeys", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(14, 2))
        ctk.CTkLabel(hc, text="Click a button, then press the key you want. Esc cancels. "
                              "F-keys work best, because every other key is also picked up "
                              "while you record a macro.",
                     font=(FONT, 12), text_color=MUTED, justify="left", wraplength=620,
                     anchor="w").pack(anchor="w", padx=18, pady=(0, 8))
        self.hk_buttons = {}
        for action, label in (("start", "Start"), ("pause", "Pause / resume"),
                              ("stop", "Stop"), ("record", "Record macro"),
                              ("overlay", "Overlay mode")):
            row = ctk.CTkFrame(hc, fg_color="transparent")
            row.pack(fill="x", padx=18, pady=3)
            ctk.CTkLabel(row, text=label, width=150, anchor="w").pack(side="left")
            b = ctk.CTkButton(row, text="", width=120, height=32, corner_radius=8,
                              fg_color=PANEL2, hover_color=BORDER,
                              command=lambda a=action: self.begin_capture(a))
            b.pack(side="left")
            self.hk_buttons[action] = b
        foot = ctk.CTkFrame(hc, fg_color="transparent")
        foot.pack(fill="x", padx=18, pady=(8, 14))
        ctk.CTkButton(foot, text="Reset to defaults", width=130, height=32, corner_radius=8,
                      fg_color=PANEL2, hover_color=BORDER,
                      command=self.reset_hotkeys).pack(side="left")
        self.hk_msg = ctk.CTkLabel(foot, text="", font=(FONT, 12), text_color=ACCENT_HI)
        self.hk_msg.pack(side="left", padx=12)

        gc = self.card(self.set_pages["Game"])
        gc.grid(row=0, column=0, sticky="ew", pady=(0, 10), padx=4)
        ctk.CTkLabel(gc, text="Game and detection", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(14, 6))
        r1 = ctk.CTkFrame(gc, fg_color="transparent")
        r1.pack(fill="x", padx=18, pady=3)
        ctk.CTkLabel(r1, text="Game window title", width=190, anchor="w").pack(side="left")
        self.title_entry = ctk.CTkEntry(r1, width=200, height=32, fg_color=PANEL2,
                                        border_color=BORDER)
        self.title_entry.insert(0, WINDOW_TITLE)
        self.title_entry.pack(side="left")
        r3 = ctk.CTkFrame(gc, fg_color="transparent")
        r3.pack(fill="x", padx=18, pady=3)
        ctk.CTkLabel(r3, text="Pause between runs (s)", width=190, anchor="w").pack(side="left")
        self.gap_entry = ctk.CTkEntry(r3, width=80, height=32, fg_color=PANEL2,
                                      border_color=BORDER)
        self.gap_entry.insert(0, f"{LOOP_GAP:g}")
        self.gap_entry.pack(side="left")
        r3b = ctk.CTkFrame(gc, fg_color="transparent")
        r3b.pack(fill="x", padx=18, pady=3)
        ctk.CTkLabel(r3b, text="Start delay (s)", width=190, anchor="w").pack(side="left")
        cur_delay = float(self.settings.get("game", {}).get("start_delay", 3))
        self.delay_slider = ctk.CTkSlider(r3b, from_=0, to=30, number_of_steps=30, width=240,
                                          progress_color=ACCENT, button_color=ACCENT_HI,
                                          command=lambda v: self.delay_val.configure(
                                              text=f"{v:.0f}s"))
        self.delay_slider.set(min(30, max(0, cur_delay)))
        self.delay_slider.pack(side="left")
        self.delay_val = ctk.CTkLabel(r3b, text=f"{cur_delay:.0f}s", width=50)
        self.delay_val.pack(side="left", padx=8)
        r3c = ctk.CTkFrame(gc, fg_color="transparent")
        r3c.pack(fill="x", padx=18, pady=3)
        ctk.CTkLabel(r3c, text="Recording delay (s)", width=190, anchor="w").pack(side="left")
        cur_rdelay = self.record_delay()
        self.rdelay_slider = ctk.CTkSlider(r3c, from_=0, to=30, number_of_steps=30, width=240,
                                           progress_color=ACCENT, button_color=ACCENT_HI,
                                           command=lambda v: self.rdelay_val.configure(
                                               text="Off" if v < 0.5 else f"{v:.0f}s"))
        self.rdelay_slider.set(cur_rdelay)
        self.rdelay_slider.pack(side="left")
        self.rdelay_val = ctk.CTkLabel(r3c, text="Off" if cur_rdelay < 0.5 else f"{cur_rdelay:.0f}s",
                                       width=50)
        self.rdelay_val.pack(side="left", padx=8)
        r5 = ctk.CTkFrame(gc, fg_color="transparent")
        r5.pack(fill="x", padx=18, pady=(10, 0))
        ctk.CTkLabel(r5, text="Mouse movement recording", width=190, anchor="w").pack(side="left")
        self.move_mode_btn = ctk.CTkSegmentedButton(
            r5, values=["Raw (camera + cursor)", "Cursor position"], command=self.set_move_mode,
            selected_color=ACCENT, selected_hover_color="#2563eb", unselected_color=PANEL2,
            unselected_hover_color=BORDER, fg_color=PANEL2)
        self.move_mode_btn.set("Cursor position" if self.settings.get("move_mode") == "cursor"
                               else "Raw (camera + cursor)")
        self.move_mode_btn.pack(side="left")
        ctk.CTkLabel(gc, text="Raw records every movement, including camera turns, but does not "
                              "scale with window size. Cursor position scales with the window but "
                              "misses camera turns (menus only).",
                     font=(FONT, 11), text_color=MUTED, anchor="w", justify="left",
                     wraplength=620).pack(anchor="w", padx=18, pady=(4, 0))
        nrow = ctk.CTkFrame(gc, fg_color="transparent")
        nrow.pack(anchor="w", padx=18, pady=(10, 0))
        ctk.CTkLabel(nrow, text="Number keys", font=(FONT, 12)).pack(side="left", padx=(0, 8))
        self.num_btns = {}
        for d in NUM_DIGITS:
            b = ctk.CTkButton(nrow, text=d, width=40, height=26, corner_radius=6, font=(FONT, 12),
                              fg_color=PANEL2, hover_color=BORDER,
                              command=lambda d=d: self.begin_num_capture(d))
            b.pack(side="left", padx=(0, 3))
            self.num_btns[d] = b
        ctk.CTkButton(nrow, text="Reset", width=48, height=26, corner_radius=6, font=(FONT, 11),
                      fg_color="transparent", hover_color=PANEL2, text_color=MUTED,
                      command=self.reset_numkeys).pack(side="left", padx=(2, 8))
        self.num_msg = ctk.CTkLabel(nrow, text="", font=(FONT, 11), text_color=ACCENT_HI)
        self.num_msg.pack(side="left")
        ctk.CTkLabel(gc, text="Only if your number row (1-5) types other characters (e.g. French keyboard). "
                              "Click a number, then press the key you use for it.",
                     font=(FONT, 11), text_color=MUTED, anchor="w", justify="left",
                     wraplength=620).pack(anchor="w", padx=18, pady=(2, 0))
        self.refresh_num_buttons()
        self.save_tiles_var = ctk.BooleanVar(value=bool(self.settings.get("save_unrecognised", False)))
        ctk.CTkSwitch(gc, text="Save a picture of every reward (to make new images)",
                      variable=self.save_tiles_var, font=(FONT, 12), progress_color=ACCENT,
                      command=self.set_save_unrecognised).pack(anchor="w", padx=18, pady=(10, 0))
        ctk.CTkLabel(gc, text="While on, every reward tile on a result screen is saved to the "
                              "unrecognised_tiles folder, once per different item. "
                              "Turn it off when you have what you need.",
                     font=(FONT, 11), text_color=MUTED, anchor="w", justify="left",
                     wraplength=620).pack(anchor="w", padx=18, pady=(2, 0))
        r4 = ctk.CTkFrame(gc, fg_color="transparent")
        r4.pack(fill="x", padx=18, pady=(8, 14))
        ctk.CTkButton(r4, text="Save", width=90, height=32, corner_radius=8, fg_color=ACCENT,
                      hover_color="#2563eb", command=self.save_game_settings).pack(side="left")
        ctk.CTkButton(r4, text="Reset to defaults", width=130, height=32, corner_radius=8,
                      fg_color=PANEL2, hover_color=BORDER,
                      command=self.reset_game_settings).pack(side="left", padx=8)
        ctk.CTkButton(r4, text="Reset learned sizes", width=150, height=32, corner_radius=8,
                      fg_color=PANEL2, hover_color=BORDER,
                      command=self.reset_learned).pack(side="left")
        self.game_msg = ctk.CTkLabel(r4, text="", font=(FONT, 12), text_color=ACCENT_HI)
        self.game_msg.pack(side="left", padx=12)

        wc = self.card(self.set_pages["App"])
        wc.grid(row=0, column=0, sticky="ew", pady=(0, 10), padx=4)
        ctk.CTkLabel(wc, text="Window", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(14, 6))
        self.top_switch = ctk.CTkSwitch(wc, text="Always on top", font=(FONT, 12),
                                        progress_color=ACCENT, command=self.set_on_top)
        if self.settings.get("always_on_top", False):
            self.top_switch.select()
        self.top_switch.pack(anchor="w", padx=18, pady=(0, 8))
        self.tray_switch = ctk.CTkSwitch(wc, text="Minimise to tray", font=(FONT, 12),
                                         progress_color=ACCENT, command=self.set_tray)
        if self.settings.get("minimise_to_tray", False):
            self.tray_switch.select()
        self.tray_switch.pack(anchor="w", padx=18, pady=(0, 4))
        self.tray_msg = ctk.CTkLabel(
            wc, text="" if pystray else "Needs one extra install: python -m pip install pystray",
            font=(FONT, 11), text_color=MUTED, anchor="w")
        self.tray_msg.pack(anchor="w", padx=18, pady=(0, 8))
        self.admin_switch = ctk.CTkSwitch(wc, text="Run as administrator on start", font=(FONT, 12),
                                          progress_color=ACCENT, command=self.set_admin)
        if self.settings.get("run_as_admin", False):
            self.admin_switch.select()
        self.admin_switch.pack(anchor="w", padx=18, pady=(0, 4))
        self.admin_msg = ctk.CTkLabel(
            wc, text=("Running as administrator now." if is_admin() else
                      "Only needed if Roblox itself runs as administrator and the shortcuts or "
                      "clicks don't work. Takes effect the next time you start the program."),
            font=(FONT, 11), text_color=MUTED, anchor="w", justify="left", wraplength=620)
        self.admin_msg.pack(anchor="w", padx=18, pady=(0, 14))

        sc = self.card(self.set_pages["Sounds"])
        sc.grid(row=0, column=0, sticky="ew", pady=(0, 10), padx=4)
        ctk.CTkLabel(sc, text="Sounds", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(14, 6))
        srow = ctk.CTkFrame(sc, fg_color="transparent")
        srow.pack(fill="x", padx=18)
        for attr, label, key in (("snd_main", "Sounds on", "sound_on"),
                                 ("snd_ui", "Button clicks", "sound_ui"),
                                 ("snd_ev", "Start, stop, rewards", "sound_events")):
            sw = ctk.CTkSwitch(srow, text=label, font=(FONT, 12), progress_color=ACCENT,
                               command=self.set_sound)
            if self.settings.get(key, True):
                sw.select()
            sw.pack(side="left", padx=(0, 18))
            setattr(self, attr, sw)
        vrow = ctk.CTkFrame(sc, fg_color="transparent")
        vrow.pack(fill="x", padx=18, pady=(10, 14))
        ctk.CTkLabel(vrow, text="Volume", width=70, anchor="w").pack(side="left")
        vol = int(self.settings.get("sound_volume", 60))
        vs = ctk.CTkSlider(vrow, from_=10, to=100, number_of_steps=9, width=220,
                           progress_color=ACCENT, button_color=ACCENT_HI,
                           command=self.set_volume)
        vs.set(vol)
        vs.pack(side="left")
        self.snd_val = ctk.CTkLabel(vrow, text=f"{vol}%", width=50)
        self.snd_val.pack(side="left", padx=8)
        ctk.CTkButton(vrow, text="Test", width=70, height=30, corner_radius=8, fg_color=PANEL2,
                      hover_color=BORDER, command=self.test_sounds).pack(side="left", padx=8)
        if not winsound:
            ctk.CTkLabel(sc, text="Sounds only work on Windows.", font=(FONT, 11),
                         text_color=MUTED).pack(anchor="w", padx=18, pady=(0, 12))

        dc = self.card(self.set_pages["Discord"])
        dc.grid(row=0, column=0, sticky="ew", pady=(0, 10), padx=4)
        ctk.CTkLabel(dc, text="Discord alerts", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(14, 2))
        ctk.CTkLabel(dc, text="Sends you a DM on discord when you get one of the items switched on "
                              "below. It also sends you a DM when the macro seems stuck (no "
                              "result for 5x the usual time)",
                     font=(FONT, 11), text_color=MUTED, anchor="w", justify="left",
                     wraplength=620).pack(anchor="w", padx=18, pady=(0, 6))
        dcfg = self.settings.get("discord", {})
        for label, key, secret in (("Your user ID", "dc_user", False),):
            r = ctk.CTkFrame(dc, fg_color="transparent")
            r.pack(fill="x", padx=18, pady=3)
            ctk.CTkLabel(r, text=label, width=130, anchor="w").pack(side="left")
            e = ctk.CTkEntry(r, width=360, show="*" if secret else "", fg_color=PANEL2,
                             border_color=BORDER)
            e.insert(0, dcfg.get("token" if secret else "user_id", ""))
            e.pack(side="left")
            setattr(self, key, e)
        r6 = ctk.CTkFrame(dc, fg_color="transparent")
        r6.pack(fill="x", padx=18, pady=(8, 4))
        ctk.CTkButton(r6, text="Save", width=90, height=32, corner_radius=8, fg_color=ACCENT,
                      hover_color="#2563eb", command=self.save_discord).pack(side="left")
        ctk.CTkButton(r6, text="Send test DM", width=120, height=32, corner_radius=8,
                      fg_color=PANEL2, hover_color=BORDER, command=self.test_discord).pack(
            side="left", padx=8)
        self.dc_msg = ctk.CTkLabel(r6, text="", font=(FONT, 12), text_color=ACCENT_HI)
        self.dc_msg.pack(side="left", padx=8)
        self.hourly_var = ctk.BooleanVar(
            value=bool(self.settings.get("discord", {}).get("hourly_summary", False)))
        ctk.CTkSwitch(dc, text="Summary of rewards while running", variable=self.hourly_var, font=(FONT, 12),
                      progress_color=ACCENT, command=self.set_hourly).pack(
            anchor="w", padx=18, pady=(12, 0))
        srow = ctk.CTkFrame(dc, fg_color="transparent")
        srow.pack(anchor="w", padx=18, pady=(8, 0))
        ctk.CTkLabel(srow, text="Send every", font=(FONT, 12)).pack(side="left")
        self.sum_btns = {}
        self.sum_menu = ctk.CTkOptionMenu(
            srow, values=[lbl for _, lbl in SUMMARY_CHOICES], width=130, height=30, corner_radius=8,
            font=(FONT, 12), dropdown_font=(FONT, 12), fg_color=PANEL2, button_color=BORDER,
            button_hover_color=ACCENT, dropdown_fg_color=PANEL2, dropdown_hover_color=BORDER,
            command=self.pick_summary)
        self.sum_menu.pack(side="left", padx=10)
        self.sum_msg = ctk.CTkLabel(srow, text="", font=(FONT, 11), text_color=ACCENT_HI)
        self.sum_msg.pack(side="left")
        self.mark_summary_choice()
        ctk.CTkLabel(dc, text="Sends your loot so far at this interval while the macro is running "
                              "in the same format as the end-of-session summary.",
                     font=(FONT, 11), text_color=MUTED, anchor="w", justify="left",
                     wraplength=620).pack(anchor="w", padx=18, pady=(2, 0))
        ctk.CTkLabel(dc, text="Alert me for", font=(FONT, 12, "bold"), anchor="w").pack(
            anchor="w", padx=18, pady=(12, 4))
        grid = ctk.CTkFrame(dc, fg_color="transparent")
        grid.pack(fill="x", padx=18)
        self.alert_vars = {}
        names = [n for _, n in REWARDS if not is_currency(n) and n.lower() not in NO_ALERT]
        for k, name in enumerate(names):
            var = ctk.BooleanVar(value=self.alert_enabled(name))
            self.alert_vars[name] = var
            sw = ctk.CTkSwitch(grid, text=name, variable=var, font=(FONT, 12),
                               progress_color=ACCENT, width=200,
                               command=lambda n=name, v=var: self.set_alert(n, v))
            sw.grid(row=k // 3, column=k % 3, sticky="w", padx=(0, 14), pady=2)
        ctk.CTkFrame(dc, fg_color="transparent", height=12).pack()

        ac = self.card(self.set_pages["More"])
        ac.grid(row=0, column=0, sticky="ew", pady=(0, 10), padx=4)
        ctk.CTkLabel(ac, text="Community", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=18, pady=(14, 6))
        ctk.CTkButton(ac, text="Join the Discord", width=150, height=34, corner_radius=8,
                      fg_color="#5865F2", hover_color="#4752c4",
                      command=lambda: webbrowser.open(DISCORD_URL)).pack(
            anchor="w", padx=18, pady=(0, 14))

    def alert_enabled(self, name):
        """Is the Discord alert switched on for this item? (never for gold, exp or gems)"""
        if is_currency(name) or str(name).strip().lower() in NO_ALERT:
            return False
        alerts = self.settings.get("discord", {}).get("alerts", {})
        if isinstance(alerts, dict):
            for k, v in alerts.items():
                if str(k).lower() == str(name).lower():
                    return bool(v)
        return str(name).strip().lower() in ALERT_DEFAULT_ON

    def set_alert(self, name, var):
        d = self.settings.setdefault("discord", {})
        if not isinstance(d.get("alerts"), dict):
            d["alerts"] = {}
        d["alerts"][name] = bool(var.get())
        self.save_settings()

    def notify(self, msg_type, **extra):
        """Ask the relay to DM you (in the background). Does nothing without a user ID."""
        uid = self.settings.get("discord", {}).get("user_id", "").strip()
        if not uid:
            return
        payload = {"user_id": uid, "type": msg_type, "wins": self.s["won"],
                   "losses": self.s["lost"], **extra}

        def work():
            ok, err = relay_send(payload, timeout=6 if self.closing else 15)
            if not ok:
                self.log(f"Discord DM failed: {err}")
        if self.closing:      # the window is about to close: send now, don't leave it to a thread
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def send_summary(self, hourly=False):
        s = self.s
        games = s["won"] + s["lost"]
        hrs = s["seconds"] / 3600
        extra = {"hourly": True, "every": round(self.summary_minutes())} if hourly else {}
        kn = {k: v["won"] + v["lost"] for k, v in s.get("kinds", {}).items()}
        if kn.get("raid") and not kn.get("mission"):
            extra["kind"] = "raid"
        elif kn.get("mission") and not kn.get("raid"):
            extra["kind"] = "mission"
        if extra.get("kind") == "raid" and s.get("raid_type"):
            extra["raid_type"] = s["raid_type"]
        self.notify("summary", games=games, minutes=round(s["seconds"] / 60),
                    per_hour=round(s["won"] / hrs, 1) if hrs > 0.01 else 0,
                    items={n: v for (_, n), v in zip(REWARDS, s["items"]) if v}, **extra)

    def summary_minutes(self):
        try:
            return min(1440.0, max(5.0, float(self.settings.get("discord", {}).get("summary_minutes", 60))))
        except (TypeError, ValueError):
            return 60.0

    def mark_summary_choice(self):
        cur = self.summary_minutes()
        near = min(SUMMARY_CHOICES, key=lambda c: abs(c[0] - cur))
        self.sum_menu.set(near[1] if abs(near[0] - cur) < 0.5 else f"{cur:g} mins")

    def pick_summary(self, label):
        mins = dict((l, m) for m, l in SUMMARY_CHOICES)[label]
        self.settings.setdefault("discord", {})["summary_minutes"] = float(mins)
        self.save_settings()
        # restart the count from now, so the next summary comes a full interval after the last one
        self.hourly_sent = int(self.s["seconds"] // (mins * 60))
        self.sum_msg.configure(text="Saved", text_color=ACCENT_HI)
        self.after(1500, lambda: self.sum_msg.configure(text=""))

    def set_hourly(self):
        d = self.settings.setdefault("discord", {})
        d["hourly_summary"] = bool(self.hourly_var.get())
        self.save_settings()

    def save_discord(self):
        self.settings.setdefault("discord", {})["user_id"] = self.dc_user.get().strip()
        self.save_settings()
        self.dc_msg.configure(text="Saved.", text_color=ACCENT_HI)

    def test_discord(self):
        self.save_discord()
        d = self.settings["discord"]
        if not d["user_id"]:
            self.dc_msg.configure(text="Enter your user ID first.",
                                  text_color=RED)
            return
        self.dc_msg.configure(text="Sending...", text_color=MUTED)

        def work():
            ok, err = relay_send({"user_id": d["user_id"], "type": "test"})
            self.after(0, lambda: self.dc_msg.configure(
                text="Sent! Check your Discord DMs." if ok else f"Failed: {err}",
                text_color=GREEN if ok else RED))
        threading.Thread(target=work, daemon=True).start()

    def sound_dir(self):
        vol = int(self.settings.get("sound_volume", 60))
        return os.path.join(SOUND_DIR, f"v{vol}")

    def play(self, name):
        """Play a built-in sound in the background, if sounds are on."""
        if not winsound or not self.settings.get("sound_on", True):
            return
        kind, notes = SOUNDS[name]
        if not self.settings.get("sound_ui" if kind == "ui" else "sound_events", True):
            return
        try:
            d = self.sound_dir()
            path = os.path.join(d, name + ".wav")
            if not os.path.exists(path):
                os.makedirs(d, exist_ok=True)
                make_wav(path, notes, int(self.settings.get("sound_volume", 60)) / 100)
            self.last_sound = time.time()
            winsound.PlaySound(os.path.abspath(path),
                               winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception:
            pass

    def on_any_click(self, event):
        if time.time() - self.last_sound < 0.2:      # an action sound just played
            return
        w = event.widget
        for _ in range(5):
            if isinstance(w, ctk.CTkSwitch):
                self.play("on" if w.get() else "off")
                return
            if isinstance(w, ctk.CTkButton):
                self.play("nav" if w in self.nav.values() else "click")
                return
            w = getattr(w, "master", None)
            if w is None:
                return

    # ---------- overlay mode: a small always-on-top window with the essentials ----------
    def toggle_overlay(self):
        if self.overlay:
            self.close_overlay()
        else:
            self.open_overlay()

    def refresh_mask_rects(self):
        """Where this program's own windows are: icons drawn in them must never count as drops."""
        rects = []
        try:
            wins = []
            if self.overlay:
                wins.append(self.overlay)
            if self.state() in ("normal", "zoomed"):
                wins.append(self)
            for w in wins:
                rects.append((w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height()))
        except Exception:
            pass
        self.mask_rects = rects

    def open_overlay(self):
        if self.overlay:
            return
        try:
            ov = ctk.CTkToplevel(self)
            ov.withdraw()
            ov.overrideredirect(True)
            ov.attributes("-topmost", True)
            ov.attributes("-alpha", 0.94)
            try:        # the program's own icon in the taskbar, not customtkinter's blue one
                ov._iconbitmap_method_called = True
                ov.iconphoto(True, self._icon_img)
                ov.after(300, lambda: ov.winfo_exists() and ov.iconphoto(True, self._icon_img))
            except Exception:
                pass
            ov.configure(fg_color=PANEL)
            box = ctk.CTkFrame(ov, fg_color=PANEL, corner_radius=0, border_width=1,
                               border_color=ACCENT)
            box.pack(fill="both", expand=True)

            head = ctk.CTkFrame(box, fg_color="transparent")
            head.pack(fill="x", padx=10, pady=(8, 2))
            self.ov_status = ctk.CTkLabel(head, text="Idle", font=(FONT, 11, "bold"), width=70,
                                          height=22, corner_radius=11, fg_color=PANEL2,
                                          text_color=MUTED)
            self.ov_status.pack(side="left")
            ctk.CTkButton(head, text="Expand", width=62, height=22, corner_radius=6,
                          fg_color=PANEL2, hover_color=BORDER, font=(FONT, 11),
                          command=self.close_overlay).pack(side="right")
            self.ov_macro_menu = MacroPicker(head, command=self.select_macro, width=200,
                                             height=24, compact=True,
                                             sound=lambda: self.play("click"))
            self.ov_macro_menu.configure(values=self.list_macros() or ["(none)"])
            self.ov_macro_menu.set(self.macro_name or "(none)")
            self.ov_macro_menu.pack(side="left", fill="x", expand=True, padx=(8, 8))

            stats = ctk.CTkFrame(box, fg_color="transparent")
            stats.pack(fill="x", padx=12, pady=(2, 0))
            self.ov_pct = ctk.CTkLabel(stats, text="0%", font=(FONT, 28, "bold"),
                                       text_color=ACCENT_HI)
            self.ov_pct.pack(side="left")
            col = ctk.CTkFrame(stats, fg_color="transparent")
            col.pack(side="left", padx=12)
            self.ov_wl = ctk.CTkLabel(col, text="0 won / 0 lost", font=(FONT, 12, "bold"),
                                      anchor="w")
            self.ov_wl.pack(anchor="w")
            self.ov_rate = ctk.CTkLabel(col, text="0.0 per hour", font=(FONT, 11),
                                        text_color=MUTED, anchor="w")
            self.ov_rate.pack(anchor="w")
            self.ov_time = ctk.CTkLabel(stats, text="0:00:00", font=(FONT, 13, "bold"))
            self.ov_time.pack(side="right")

            cur = ctk.CTkFrame(box, fg_color="transparent")
            cur.pack(fill="x", padx=12, pady=(6, 0))
            self.ov_cur = []
            for i in [i for i, (_, n) in enumerate(REWARDS) if is_currency(n)]:
                num = ctk.CTkLabel(cur, text="0", font=(FONT, 13, "bold"), text_color=ACCENT_HI)
                num.pack(side="left")
                ctk.CTkLabel(cur, text=REWARDS[i][1].lower(), font=(FONT, 10),
                             text_color=MUTED).pack(side="left", padx=(3, 12))
                self.ov_cur.append((i, num))

            grid = ctk.CTkFrame(box, fg_color="transparent")
            grid.pack(fill="x", padx=8, pady=(8, 0))
            self.ov_items = []
            tile_ids = [i for i, (_, n) in enumerate(REWARDS) if not is_currency(n)]
            self.ov_ids, self.ov_cells, self.ov_sig = tile_ids, {}, None
            self.ov_grid = grid
            self.ov_hint = ctk.CTkLabel(grid, text="Rewards show up here", font=(FONT, 11),
                                        text_color=MUTED)
            for c in range(3):
                grid.grid_columnconfigure(c, weight=1, uniform="o")
            for pos, i in enumerate(tile_ids):
                cell = ctk.CTkFrame(grid, fg_color=PANEL2, corner_radius=8)
                self.ov_cells[i] = cell
                if self.icons_small[i]:
                    ctk.CTkLabel(cell, text="", image=self.icons_small[i]).pack(
                        side="left", padx=(6, 2), pady=4)
                ctk.CTkLabel(cell, text=REWARDS[i][1], font=(FONT, 10), text_color=MUTED,
                             anchor="w").pack(side="left", padx=(0, 4))
                num = ctk.CTkLabel(cell, text="0", font=(FONT, 12, "bold"), text_color=MUTED)
                num.pack(side="right", padx=(0, 8))
                self.ov_items.append((i, num))

            prow = ctk.CTkFrame(box, fg_color="transparent")
            prow.pack(fill="x", padx=12, pady=(8, 0))
            self.ov_clock = ctk.CTkLabel(prow, text="", font=(FONT, 11, "bold"), width=86,
                                         anchor="e")
            self.ov_clock.pack(side="right", padx=(8, 0))
            self.ov_bar = ctk.CTkProgressBar(prow, height=6, progress_color=ACCENT,
                                             fg_color=PANEL2)
            self.ov_bar.set(0)
            self.ov_last_prog = None
            self.ov_bar.pack(side="left", fill="x", expand=True)

            btns = ctk.CTkFrame(box, fg_color="transparent")
            btns.pack(fill="x", padx=10, pady=(8, 10))
            for text, cmd, fg, tc in (("Start", self.start, ACCENT, "white"),
                                      ("Pause", self.toggle_pause, PANEL2, TEXT),
                                      ("Stop", self.stop, PANEL2, RED)):
                ctk.CTkButton(btns, text=text, height=26, corner_radius=8, fg_color=fg,
                              hover_color=BORDER, text_color=tc, font=(FONT, 12),
                              command=cmd).pack(side="left", expand=True, fill="x", padx=2)

            # drag the window by anything that isn't a button
            drag = {}

            def press(e):
                drag["dx"], drag["dy"] = e.x_root - ov.winfo_x(), e.y_root - ov.winfo_y()

            def move(e):
                ov.geometry(f"+{e.x_root - drag['dx']}+{e.y_root - drag['dy']}")

            def release(e):
                self.settings["overlay_pos"] = [ov.winfo_x(), ov.winfo_y()]
                self.save_settings()
            for wdg in (box, head, stats, col, cur, grid, prow, self.ov_clock, self.ov_pct,
                        self.ov_wl, self.ov_rate, self.ov_time, self.ov_status):
                wdg.bind("<ButtonPress-1>", press, add="+")
                wdg.bind("<B1-Motion>", move, add="+")
                wdg.bind("<ButtonRelease-1>", release, add="+")

            ov.update_idletasks()
            x, y = (self.settings.get("overlay_pos") or [24, 24])[:2]
            sw, sh = ov.winfo_screenwidth(), ov.winfo_screenheight()
            x, y = min(max(0, int(x)), sw - 80), min(max(0, int(y)), sh - 80)
            ov.geometry(f"+{x}+{y}")
            ov.deiconify()
            self.overlay = ov
            self.ui_cache.clear()
            self.withdraw()
            self.update_overlay()
            self.log("Overlay mode on")
        except Exception as e:
            self.overlay = None
            self.log(f"Could not open the overlay: {e}")

    def close_overlay(self):
        ov, self.overlay = self.overlay, None
        if ov:
            try:
                self.settings["overlay_pos"] = [ov.winfo_x(), ov.winfo_y()]
                self.save_settings()
                ov.destroy()
            except Exception:
                pass
        self.ui_cache.clear()
        self.deiconify()
        self.state("normal")
        self.lift()
        self.update_ui()
        self.log("Overlay mode off")

    def update_overlay(self):
        try:
            # After the screen sleeps or a monitor is re-detected, Windows can change the display
            # scaling and the overlay's text grows while its window stays small (so it looks cut
            # off). Keep the window exactly as big as its contents.
            ov = self.overlay
            rw, rh = ov.winfo_reqwidth(), ov.winfo_reqheight()
            if abs(ov.winfo_width() - rw) > 3 or abs(ov.winfo_height() - rh) > 3:
                tk.Toplevel.geometry(ov, f"{rw}x{rh}+{ov.winfo_x()}+{ov.winfo_y()}")
        except Exception:
            pass
        try:
            s = self.s
            games = s["won"] + s["lost"]
            if self.recording:
                look = ("Recording", "#3b1d2a", RED)
            else:
                look = {"running": ("Running", "#10331f", GREEN),
                        "paused": ("Paused", "#3a3210", YELLOW),
                        "idle": ("Idle", PANEL2, MUTED)}[self.state_name]
            self.put(self.ov_status, text=look[0], fg_color=look[1], text_color=look[2])
            self.put(self.ov_pct, text=f"{s['won'] / games * 100:.0f}%" if games else "0%")
            self.put(self.ov_wl, text=f"{s['won']} won / {s['lost']} lost")
            hrs = s["seconds"] / 3600
            self.put(self.ov_rate, text=f"{s['won'] / hrs:.1f} per hour" if hrs > 0.01
                     else "0.0 per hour")
            self.put(self.ov_time, text=hms(s["seconds"]))
            playing = self.state_name != "idle" and not self.recording
            self.put(self.ov_clock, text=self.clock_text if playing else "")
            prog = round(self.progress_val if playing else 0.0, 3)
            if prog != getattr(self, "ov_last_prog", None):
                self.ov_last_prog = prog
                self.ov_bar.set(prog)
            for i, lab in self.ov_cur:
                self.put(lab, text=short_num(s["items"][i]))
            for i, lab in self.ov_items:
                v = s["items"][i]
                self.put(lab, text=f"{v:,}", text_color=TEXT if v else MUTED)
            ids = tuple(i for i in self.ov_ids if s["items"][i] > 0)
            if ids != self.ov_sig:
                self.ov_sig = ids
                self.layout_cells(self.ov_cells, ids, 3, 2, self.ov_hint)
        except Exception:
            pass

    def known_title_scale(self, h):
        """Title size learned for a window about this tall (within 3%), or None."""
        best = None
        for kh, sc in self.det.get("by_h", {}).items():
            try:
                kh = float(kh)
            except ValueError:
                continue
            if abs(h - kh) / kh < 0.03 and (best is None or abs(h - kh) < abs(h - best[0])):
                best = (kh, sc)
        return best[1] * (h / best[0]) if best else None

    def learn_title_scale(self, h, scale):
        """Remember which title size works at this window height, so no re-testing is needed."""
        known = self.known_title_scale(h)
        if known and abs(known - scale) / scale < 0.02:
            return
        self.det.setdefault("by_h", {})[str(int(h))] = round(scale, 3)
        self.det["title_scale"], self.det["title_ref_h"] = round(scale, 3), int(h)
        self.settings["detect"] = self.det
        self.save_settings()
        self.log(f"Learned the result screen size for a {int(h)}px tall window")

    def known_icon_scale(self, path, h):
        """Size learned for this one icon at a window about this tall (within 3%), or None."""
        for store in ("wide", "icons"):         # a confident far-off size beats an ordinary one
            best = None
            for kh, sc in self.det.get(store, {}).get(path, {}).items():
                try:
                    kh = float(kh)
                except ValueError:
                    continue
                if abs(h - kh) / kh < 0.03 and (best is None or abs(h - kh) < abs(h - best[0])):
                    best = (kh, sc)
            if best:
                return best[1] * (h / best[0])
        return None

    def learn_icon_scale(self, path, h, scale, quiet=False, wide=False):
        """Remember how big this icon is on screen at this window height."""
        known = self.known_icon_scale(path, h)
        if known and abs(known - scale) / scale < 0.02:
            return
        store = "wide" if wide else "icons"
        self.det.setdefault(store, {}).setdefault(path, {})[str(int(h))] = round(scale, 3)
        if wide:
            self.det.get("icons", {}).get(path, {}).pop(str(int(h)), None)
        else:
            self.det.get("wide", {}).get(path, {}).pop(str(int(h)), None)
        self.settings["detect"] = self.det
        self.save_settings()
        if not quiet:
            self.log(f"Learned the on-screen size of {path}")

    def set_sound(self):
        self.settings["sound_on"] = bool(self.snd_main.get())
        self.settings["sound_ui"] = bool(self.snd_ui.get())
        self.settings["sound_events"] = bool(self.snd_ev.get())
        self.save_settings()

    def set_volume(self, v):
        self.settings["sound_volume"] = int(round(v / 10) * 10)
        self.snd_val.configure(text=f"{self.settings['sound_volume']}%")
        self.save_settings()

    def test_sounds(self):
        self.play("start")
        self.after(450, lambda: self.play("stop"))

    def set_tray(self):
        on = bool(self.tray_switch.get())
        self.settings["minimise_to_tray"] = on
        self.save_settings()
        if on and not pystray:
            self.tray_msg.configure(text="pystray isn't installed. Run: python -m pip install "
                                         "pystray, then restart the program.",
                                    text_color=RED)

    def set_admin(self):
        on = bool(self.admin_switch.get())
        self.settings["run_as_admin"] = on
        self.save_settings()
        self.admin_msg.configure(
            text=("On. Windows will ask for permission each time the program starts. "
                  "Close and reopen it to apply." if on else
                  "Off. Close and reopen the program to apply."), text_color=ACCENT_HI)

    def on_unmap(self, event):
        if (event.widget is self and self.settings.get("minimise_to_tray") and pystray
                and not self.tray_icon and self.state() == "iconic"):
            self.after(50, self.to_tray)

    def to_tray(self):
        if self.tray_icon:
            return
        try:
            img = Image.open(io.BytesIO(base64.b64decode(ICON_PNG_B64)))
            menu = pystray.Menu(
                pystray.MenuItem("Show", lambda: self.cmd_q.put("tray_show"), default=True),
                pystray.MenuItem("Quit", lambda: self.cmd_q.put("tray_quit")))
            self.tray_icon = pystray.Icon("redpanda", img, APP_NAME, menu)
            self.tray_icon.run_detached()
            self.withdraw()
        except Exception as e:
            self.tray_icon = None
            self.log(f"Could not minimise to tray: {e}")

    def tray_show(self):
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        self.tray_icon = None
        self.deiconify()
        self.state("normal")
        self.lift()

    def set_on_top(self):
        on = bool(self.top_switch.get())
        self.attributes("-topmost", on)
        self.settings["always_on_top"] = on
        self.save_settings()

    def set_move_mode(self, value):
        self.settings["move_mode"] = "raw" if value.startswith("Raw") else "cursor"
        self.save_settings()
        self.game_msg.configure(text="Saved. Applies to your next recording.")

    def reset_game_settings(self):
        """Put the Game tab back to how it ships: Roblox, 1.5s pause, 3s start delay, no recording delay, raw mode."""
        self.settings["game"] = {"window_title": "Roblox", "loop_gap": 1.5, "start_delay": 3,
                                 "record_delay": 0}
        self.settings["move_mode"] = "raw"
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, "Roblox")
        self.gap_entry.delete(0, "end")
        self.gap_entry.insert(0, "1.5")
        self.delay_slider.set(3)
        self.delay_val.configure(text="3s")
        self.rdelay_slider.set(0)
        self.rdelay_val.configure(text="Off")
        self.move_mode_btn.set("Raw (camera + cursor)")
        self.apply_settings()
        self.save_settings()
        self.game_msg.configure(text="Reset to defaults.")

    def reset_learned(self):
        """Forget every on-screen size the program has learned (title and reward icons), e.g. after
        copying the folder from a PC with a different screen. They are learned again on the next result."""
        self.settings.pop("detect", None)
        self.det = self.load_det()
        self.save_settings()
        self.game_msg.configure(text="Learned sizes cleared. They are learned again on the next result screen.")
        self.log("Learned on-screen sizes cleared")

    def save_game_settings(self):
        try:
            gap = float(self.gap_entry.get().replace(",", "."))
        except ValueError:
            self.game_msg.configure(text="Pause must be a number.")
            return
        self.settings["game"] = {"window_title": self.title_entry.get().strip() or "Roblox",
                                 "loop_gap": min(60.0, max(0.0, gap)),
                                 "start_delay": round(self.delay_slider.get()),
                                 "record_delay": round(self.rdelay_slider.get())}
        self.apply_settings()
        self.save_settings()
        self.game_msg.configure(text="Saved.")

    # ---------- macro library ----------
    def macro_path(self, name):
        return os.path.join(MACROS_DIR, name + ".json")

    def list_macros(self):
        try:
            order = [b.lower() for b in BUILTIN_MACROS]
            return sorted((f[:-5] for f in os.listdir(MACROS_DIR) if f.lower().endswith(".json")),
                          key=lambda n: (0, order.index(n.lower()), "") if n.lower() in order
                          else (1, 0, n.lower()))
        except OSError:
            return []

    def clean_name(self, name):
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(name)).strip(" .")
        return name[:40] or "Macro"

    def unique_name(self, base):
        base = self.clean_name(base)
        existing = {n.lower() for n in self.list_macros()}
        name, i = base, 2
        while name.lower() in existing:
            name = f"{base} ({i})"
            i += 1
        return name

    def validate_macro(self, d):
        """Returns (clean macro, None) or (None, reason). Used for every macro that is loaded."""
        if not isinstance(d, dict) or not isinstance(d.get("events"), list) or not d["events"]:
            return None, "no events found"
        if len(d["events"]) > 100000:
            return None, "too many events"
        clean = []
        for ev in d["events"]:
            try:
                typ, t = ev["type"], float(ev["t"])
                if typ in ("key_down", "key_up"):
                    key = str(ev["key"]).lower()
                    if key in BLOCKED_KEYS:
                        return None, f"it uses the blocked key '{key}'"
                    clean.append({"t": t, "type": typ, "key": key})
                elif typ in ("mouse_down", "mouse_up"):
                    x, y, btn = float(ev["x"]), float(ev["y"]), ev.get("button", "left")
                    if btn not in ("left", "right", "middle"):
                        return None, "a click has an unknown button"
                    if not (-0.05 <= x <= 1.05 and -0.05 <= y <= 1.05):
                        return None, "a click is outside the game window"
                    clean.append({"t": t, "type": typ, "x": x, "y": y, "button": btn})
                elif typ == "mouse_rel":
                    dx, dy = int(ev["dx"]), int(ev["dy"])
                    if abs(dx) > 20000 or abs(dy) > 20000:
                        return None, "a mouse movement is too large"
                    clean.append({"t": t, "type": typ, "dx": dx, "dy": dy})
                elif typ == "mouse_move":
                    x, y = float(ev["x"]), float(ev["y"])
                    if not (-0.05 <= x <= 1.05 and -0.05 <= y <= 1.05):
                        return None, "a mouse position is outside the game window"
                    clean.append({"t": t, "type": typ, "x": x, "y": y})
                elif typ == "click_image":
                    # find a button by its picture (in the images folder) and click it
                    raw = ev.get("images") or [[ev["image"], 0, 0]]
                    imgs = []
                    for it in raw[:6]:
                        nm = os.path.basename(str(it[0]))
                        if not re.fullmatch(r"[\w .()-]{1,60}\.png", nm):
                            return None, "a find-and-click step has an invalid image name"
                        imgs.append([nm, float(it[1]) if len(it) > 1 else 0.0,
                                     float(it[2]) if len(it) > 2 else 0.0])
                    # the Finish button is gold early on and dark at the end of a raid: always
                    # look for both, whatever the macro file lists
                    if imgs[0][0] == "end_button.png" and not any(
                            i[0] == "end_button_dark.png" for i in imgs):
                        imgs.append(["end_button_dark.png", 46.0, 2.0])
                    name = imgs[0][0]
                    x, y = float(ev.get("x", 0.5)), float(ev.get("y", 0.5))
                    if not (-0.05 <= x <= 1.05 and -0.05 <= y <= 1.05):
                        return None, "a find-and-click fallback position is outside the window"
                    clean.append({"t": t, "type": typ, "image": name, "images": imgs, "x": x, "y": y,
                                  "button": "left",
                                  "clicks": max(1, min(80, int(ev.get("clicks", 1)))),
                                  "gap": max(0.03, min(1.0, float(ev.get("gap", 0.16)))),
                                  "span": max(0.0, min(60.0, float(ev.get("span", 0.0)))),
                                  "timeout": max(1.0, min(30.0, float(ev.get("timeout", 8.0))))})
                else:
                    return None, f"unknown event type '{typ}'"
            except (KeyError, TypeError, ValueError, AttributeError):
                return None, "an event is malformed"
        clean.sort(key=lambda e: e["t"])
        base = clean[0]["t"]
        for e in clean:
            e["t"] = round(e["t"] - base, 3)
        try:
            rw, rh = int(d.get("ref_w") or 0), int(d.get("ref_h") or 0)
        except (TypeError, ValueError):
            rw = rh = 0
        last = clean[-1]["t"]
        try:
            # the saved file keeps the full length as "duration" (time after the last event)
            length = max(float(d.get("length") or 0), float(d.get("duration") or 0))
        except (TypeError, ValueError):
            length = 0.0
        length = min(length, last + 600.0)      # an imported file can't add more than 10 min of waiting
        return {"ref_w": rw, "ref_h": rh, "window_found": bool(d.get("window_found")),
                "duration": max(last, length), "events": clean}, None

    def read_macro_file(self, path):
        try:
            if os.path.getsize(path) > 20_000_000:
                return None, "file is too large"
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return None, "not a valid macro file"
        return self.validate_macro(d)

    def write_macro(self, name, macro):
        os.makedirs(MACROS_DIR, exist_ok=True)
        with open(self.macro_path(name), "w", encoding="utf-8") as f:
            json.dump(macro, f)

    def migrate_builtin_names(self):
        """The built-in macros used to be saved as '<name> - REDPANDA'. They are tagged now, so the
        suffix is dropped from the file name (and from the remembered active macro)."""
        suffix = " - REDPANDA"
        try:
            for f in os.listdir(MACROS_DIR):
                stem = f[:-5]
                if not (f.lower().endswith(".json") and stem.upper().endswith(suffix.upper())):
                    continue
                new = stem[:-len(suffix)].rstrip()
                if is_builtin(new) and not os.path.exists(self.macro_path(new)):
                    os.rename(os.path.join(MACROS_DIR, f), self.macro_path(new))
                    if self.settings.get("active_macro") == stem:
                        self.settings["active_macro"] = new
                        self.save_settings()
        except OSError:
            pass

    def load_active_macro(self):
        os.makedirs(MACROS_DIR, exist_ok=True)
        self.migrate_builtin_names()
        if os.path.exists(MACRO_FILE) and not self.list_macros():   # move the old single macro
            m, _ = self.read_macro_file(MACRO_FILE)
            if m:
                self.write_macro("Default", m)
                try:
                    os.replace(MACRO_FILE, MACRO_FILE + ".old")
                except OSError:
                    pass
        names = self.list_macros()
        want = self.settings.get("active_macro")
        self.set_active(want if want in names else (names[0] if names else None), save=False)

    def set_active(self, name, save=True):
        macro = None
        if name:
            macro, err = self.read_macro_file(self.macro_path(name))
            if macro is None:
                self.log(f"Could not load '{name}': {err}")
                name = None
        self.macro_name, self.macro = name, macro
        if save:
            self.settings["active_macro"] = name
            self.save_settings()
        if hasattr(self, "macro_menu"):
            self.refresh_macro_ui()

    def refresh_macro_ui(self):
        names = self.list_macros() or ["(none)"]
        cur = self.macro_name or "(none)"
        menus = [self.macro_menu, self.dash_macro_menu]
        if self.overlay and getattr(self, "ov_macro_menu", None):
            menus.append(self.ov_macro_menu)
        for menu in menus:
            try:
                menu.configure(values=names)
                menu.set(cur)
            except Exception:
                pass
        self.fill_macro_box()
        if self.state_name == "idle":
            self.step_detail = self.idle_text()

    def select_macro(self, name):
        if self.recording:
            self.log("Stop recording first")
        elif name != "(none)" and name in self.list_macros():
            self.set_active(name)
            self.log(f"Macro selected: {name}"
                     + (" (applies from the next run)" if self.state_name != "idle" else ""))
            return
        self.refresh_macro_ui()

    def import_macros(self):
        if self.recording:
            return
        paths = filedialog.askopenfilenames(
            parent=self, title="Import macro",
            filetypes=[("Macro files", "*.json"), ("All files", "*.*")])
        last, bad = None, []
        for path in paths:
            m, err = self.read_macro_file(path)
            if m is None:
                bad.append(f"{os.path.basename(path)}: {err}")
                continue
            name = self.unique_name(os.path.splitext(os.path.basename(path))[0])
            self.write_macro(name, m)
            last = name
            self.log(f"Imported '{name}' ({len(m['events'])} events)")
        for b in bad:
            self.log(f"Not imported - {b}")
        if last:
            self.set_active(last)
            messagebox.showinfo(APP_NAME, "Imported. A macro presses keys and clicks for you, so "
                                          "read through the Recorded events list before running "
                                          "it.", parent=self)
        else:
            self.refresh_macro_ui()
        if bad:
            messagebox.showwarning(APP_NAME, "Some files were not imported:\n\n" + "\n".join(bad),
                                   parent=self)

    def export_macro(self):
        if not self.macro_name:
            self.log("No macro selected to export")
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="Export macro", defaultextension=".json",
            initialfile=self.macro_name + ".json", filetypes=[("Macro files", "*.json")])
        if not path:
            return
        try:
            shutil.copyfile(self.macro_path(self.macro_name), path)
            self.log(f"Exported to {path}")
        except OSError as e:
            self.log(f"Export failed: {e}")

    def rename_macro(self):
        if not self.macro_name or self.recording:
            return
        if self.state_name != "idle":
            self.log("Stop the macro before renaming")
            return
        new = ctk.CTkInputDialog(text="New name for this macro:", title="Rename macro").get_input()
        if not new:
            return
        new = self.clean_name(new)
        others = {n.lower() for n in self.list_macros()} - {self.macro_name.lower()}
        if new.lower() in others:
            self.log(f"A macro called '{new}' already exists")
            return
        try:
            os.replace(self.macro_path(self.macro_name), self.macro_path(new))
        except OSError as e:
            self.log(f"Rename failed: {e}")
            return
        self.set_active(new)

    def confirm_builtin_delete(self, name):
        """A proper warning for the macros that come with the program. True = delete it."""
        result = {"ok": False}
        dlg = ctk.CTkToplevel(self)
        dlg.title("Delete built-in macro")
        dlg.configure(fg_color=BG)
        dlg.resizable(False, False)
        dlg.transient(self)
        w, h = 470, 360
        try:
            x = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
            y = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 3)
        except Exception:
            x, y = 200, 150
        dlg.geometry(f"{w}x{h}+{x}+{y}")
        card = ctk.CTkFrame(dlg, fg_color=PANEL, corner_radius=14, border_width=1,
                            border_color=BORDER)
        card.pack(fill="both", expand=True, padx=14, pady=14)
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(18, 6))
        ctk.CTkLabel(head, text="!", width=40, height=40, corner_radius=20, fg_color="#3b1d2a",
                     text_color=RED, font=(FONT, 20, "bold")).pack(side="left")
        col = ctk.CTkFrame(head, fg_color="transparent")
        col.pack(side="left", padx=12)
        ctk.CTkLabel(col, text="Delete a built-in macro?", font=(FONT, 16, "bold"),
                     anchor="w").pack(anchor="w")
        line = ctk.CTkFrame(col, fg_color="transparent")
        line.pack(anchor="w", pady=(2, 0))
        ctk.CTkLabel(line, text=name, font=(FONT, 12), text_color=MUTED).pack(side="left")
        ctk.CTkLabel(line, text=BUILTIN_TAG, font=(FONT, 9, "bold"), height=16, corner_radius=8,
                     fg_color="#172554", text_color=ACCENT_HI, width=54).pack(side="left", padx=8)
        ctk.CTkLabel(card, text="This macro comes with RedPanda Macro and is set up to work at any "
                                "screen size. Once it's deleted you can't get it back from inside "
                                "the program, only by copying it in again from the original download.\n\n"
                                "Use Export first if you want to keep a copy.",
                     font=(FONT, 12), text_color=MUTED, justify="left", anchor="w",
                     wraplength=w - 80).pack(anchor="w", padx=22, pady=(8, 10))
        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        ok = ctk.CTkCheckBox(card, text="I understand, delete it", font=(FONT, 12),
                             fg_color=RED, hover_color="#b91c1c", border_color=BORDER)
        ok.pack(anchor="w", padx=22, pady=(0, 12))
        btn_row.pack(fill="x", padx=20, pady=(0, 18))

        def close(val=False):
            result["ok"] = val
            try:
                dlg.grab_release()
            except Exception:
                pass
            dlg.destroy()
        cancel = ctk.CTkButton(btn_row, text="Cancel", height=36, corner_radius=10, fg_color=PANEL2,
                               hover_color=BORDER, command=close)
        cancel.pack(side="left", expand=True, fill="x", padx=(0, 6))
        delete = ctk.CTkButton(btn_row, text="Delete macro", height=36, corner_radius=10,
                               fg_color="#3b1d2a", hover_color="#7f1d1d", text_color=RED,
                               state="disabled", command=lambda: close(True))
        delete.pack(side="left", expand=True, fill="x", padx=(6, 0))
        ok.configure(command=lambda: delete.configure(state="normal" if ok.get() else "disabled"))
        dlg.protocol("WM_DELETE_WINDOW", close)
        dlg.bind("<Escape>", lambda e: close())

        def show():
            try:
                dlg.grab_set()
                dlg.focus_force()
                cancel.focus_set()
            except Exception:
                pass
        dlg.after(150, show)
        self.wait_window(dlg)
        return result["ok"]

    def delete_macro(self):
        if not self.macro_name or self.recording:
            return
        if self.state_name != "idle":
            self.log("Stop the macro before deleting")
            return
        if is_builtin(self.macro_name):
            if not self.confirm_builtin_delete(self.macro_name):
                return
        elif not messagebox.askyesno(APP_NAME, f"Delete '{self.macro_name}'?\n\nExport it first if "
                                               "you want to keep a copy.", parent=self):
            return
        try:
            os.remove(self.macro_path(self.macro_name))
        except OSError as e:
            self.log(f"Delete failed: {e}")
            return
        names = self.list_macros()
        self.set_active(names[0] if names else None)
        self.log("Macro deleted")

    def test_detection(self):
        threading.Thread(target=self._test_detection, daemon=True).start()

    def _test_detection(self):
        """Countdown, grab the screen, try each reward image at many sizes, report scores."""
        try:
            for n in (4, 3, 2, 1):
                self.test_text = f"Capturing in {n}... show the rewards screen and uncover it"
                time.sleep(1)
            self.test_text = "Searching..."
            l, t, w, h, found = game_rect()
            with mss.mss() as sct:
                shot = sct.grab({"left": l, "top": t, "width": w, "height": h})
            frame = np.array(shot)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            if self.mask_rects:
                blank_rects(gray, self.mask_rects, l, t)
            scales = [0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5]
            lines = [f"Searched {'the Roblox window' if found else 'the primary screen'}"
                     f" ({w} x {h})"]
            best_all = (0.0, 1.0)
            title_best = (0.0, 1.0)
            title_scores = []
            icon_scales = {}
            hit_list = []
            items = [(p, n, True) for p, n in REWARDS] + [(f, "Win screen (" + f + ")", False) for f in WIN_IMAGES if os.path.exists(img_path(f))] + [(f, "Fail screen (" + f + ")", False) for f in FAIL_IMAGES if os.path.exists(img_path(f))]
            for path, name, is_reward in items:
                tpl = cv2.imread(img_path(path), cv2.IMREAD_COLOR)
                if tpl is None:
                    if is_reward and not name.startswith("Reward "):
                        lines.append(f"{name}: {path} not found in the images folder")
                    continue
                if not is_reward:       # win / fail title: fine size scan on edges
                    tg = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
                    small = cv2.resize(cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY), None, fx=0.5,
                                       fy=0.5, interpolation=cv2.INTER_AREA)
                    fe = edge_map(small)
                    tb = (0.0, 1.0)
                    for k in range(36):
                        sc = 0.4 + 0.025 * k
                        v = title_score(fe, tg, sc)
                        if v > tb[0]:
                            tb = (v, sc)
                    ok = tb[0] >= TITLE_THRESH
                    title_scores.append((name, tb[0]))
                    lines.append(f"{name}: best {tb[0]:.2f} at {tb[1]:.2f}x "
                                 f"({'found' if ok else 'not found'})")
                    if ok and tb[0] > title_best[0]:
                        title_best = tb
                    continue
                tpl, mk0, info0 = tighten(tpl)        # match on the icon, not the tile around it
                best = (0.0, 1.0, None, 0, 0)
                for sc in scales:
                    size = (max(1, int(tpl.shape[1] * sc)), max(1, int(tpl.shape[0] * sc)))
                    if min(size) < 8 or size[0] > gray.shape[1] or size[1] > gray.shape[0]:
                        continue
                    img = cv2.resize(tpl, size, interpolation=cv2.INTER_AREA if sc < 1
                                     else cv2.INTER_LINEAR)
                    mm = cv2.minMaxLoc(cv2.matchTemplate(gray, img, cv2.TM_CCOEFF_NORMED))
                    if mm[1] > best[0]:
                        best = (float(mm[1]), sc, mm[3], img.shape[1], img.shape[0])
                if best[0] >= 0.5 and best[2] is not None:      # fine search around the best size
                    c0 = best[1]
                    for k in range(-8, 9):
                        sc = c0 * (1 + 0.012 * k)
                        size = (max(1, int(tpl.shape[1] * sc)), max(1, int(tpl.shape[0] * sc)))
                        if min(size) < 8 or size[0] > gray.shape[1] or size[1] > gray.shape[0]:
                            continue
                        img = cv2.resize(tpl, size, interpolation=cv2.INTER_AREA if sc < 1
                                         else cv2.INTER_LINEAR)
                        mm = cv2.minMaxLoc(cv2.matchTemplate(gray, img, cv2.TM_CCOEFF_NORMED))
                        if mm[1] > best[0]:
                            best = (float(mm[1]), sc, mm[3], img.shape[1], img.shape[0])
                verdict = "found" if best[0] >= LOW_THRESHOLD else "not found"
                if best[0] >= LOW_THRESHOLD and best[2] is not None:
                    # the same checks a real run makes, so "found" here means "would be counted"
                    img = cv2.resize(tpl, (best[3], best[4]), interpolation=cv2.INTER_AREA
                                     if best[1] < 1 else cv2.INTER_LINEAR)
                    bx, by = best[2]
                    reg = gray[by:by + best[4], bx:bx + best[3]]
                    if mk0 is not None and reg.shape == img.shape:
                        mk = cv2.resize(mk0.astype(np.uint8), (img.shape[1], img.shape[0]),
                                        interpolation=cv2.INTER_NEAREST).astype(bool)
                        usable = True
                    else:
                        mk, usable = icon_mask(img)
                    if best[0] < THRESHOLD and not usable:
                        verdict = "rejected, under 0.85 and no clear icon"
                    elif best[0] < 0.95 and hue_differs(tpl, reg):
                        verdict = "rejected, wrong colour"
                    elif usable and not icon_agrees(img, mk, reg):
                        verdict = "rejected, only its background matches"
                    elif not usable and best[0] < 0.97:
                        verdict = "rejected, image is mostly tile background: crop it tighter"
                lines.append(f"{name}: best {best[0]:.2f} at {best[1]:.2f}x ({verdict})")
                ok_hit = verdict == "found"
                if is_reward and ok_hit and best[0] >= 0.88:    # a real match, not a lookalike
                    icon_scales[path] = (best[0], best[1])
                if is_reward and (ok_hit or best[0] < THRESHOLD) and best[0] > best_all[0]:
                    best_all = (best[0], best[1])
                if is_reward and ok_hit and best[2] is not None:
                    f0 = best[3] / max(1, tpl.shape[1])
                    hit_list.append((name, (best[2][0] - info0[0] * f0, best[2][1] - info0[1] * f0,
                                            info0[2] * f0, info0[3] * f0)))
            if (any(n.startswith('Win') and v >= TITLE_THRESH for n, v in title_scores)
                    and any(n.startswith('Fail') and v >= TITLE_THRESH for n, v in title_scores)):
                lines.append("Warning: win and fail images both match this screen. Crop only the "
                             "word that differs (COMPLETED / FAILED), not the whole banner.")
            new_det = dict(self.det) if isinstance(self.det, dict) else {"scale": 1.0}
            if title_best[0] >= TITLE_THRESH:
                new_det["title_scale"], new_det["title_ref_h"] = title_best[1], h
                new_det.setdefault("by_h", {})[str(int(h))] = round(title_best[1], 3)
                lines.append(f"Result screen found at {title_best[1]:.2f}x. Saved.")
            if best_all[0] >= 0.75:
                # the overall size is what most of the clear matches agree on, so one oddly
                # sized image can't drag every other icon with it
                votes = sorted(sc for v, sc in icon_scales.values() if v >= 0.9)
                if len(votes) >= 2:
                    best_all = (best_all[0], votes[len(votes) // 2])
                new_det.update(scale=best_all[1], ref_h=h)
                icons = {p: dict(m) for p, m in new_det.get("icons", {}).items()}
                wide = {p: dict(m) for p, m in new_det.get("wide", {}).items()}
                for p, (v, sc) in icon_scales.items():
                    key = str(int(h))
                    if 0.7 <= sc / best_all[1] <= 1.4:      # an ordinary size
                        icons.setdefault(p, {})[key] = round(sc, 3)
                        wide.get(p, {}).pop(key, None)
                    elif v >= 0.93:                         # far from the rest, but a near-perfect match
                        wide.setdefault(p, {})[key] = round(sc, 3)
                        icons.get(p, {}).pop(key, None)
                new_det["icons"] = icons
                new_det["wide"] = wide
            if best_all[0] >= 0.75 or title_best[0] >= TITLE_THRESH:
                self.det = new_det
                self.settings["detect"] = self.det
                self.save_settings()
            if best_all[0] >= 0.75:
                if abs(best_all[1] - 1.0) < 0.05:
                    lines.append("Sizes match. No adjustment needed.")
                else:
                    lines.append(f"Calibrated: icons on screen are {best_all[1]:.2f}x the size "
                                 f"of your screenshots. Saved.")
                if len(icon_scales) > 1:
                    lines.append(f"Saved the size of each icon separately ({len(icon_scales)} found).")
                if best_all[0] < THRESHOLD:
                    lines.append(f"Close, but under THRESHOLD ({THRESHOLD}). "
                                 f"Lower it to about 0.75 in the file.")
            else:
                lines.append("No reward icon matched well. Make sure a reward from your list "
                             "is visible on the main screen, or retake the screenshots.")
            if hit_list and OCR_ENABLED:
                self.test_text = "\n".join(lines) + "\nReading numbers (first time loads the text model)..."
                counts = self.read_counts(frame, [b for _, b in hit_list])
                for (name, _), q in zip(hit_list, counts):
                    lines.append(f"{name}: number read as {q}" if q else
                                 f"{name}: no number next to it, counts as 1")
            self.test_text = "\n".join(lines)
        except Exception as e:
            self.test_text = f"Test failed: {e}"

    # ================= recording =================
    def toggle_record(self):
        if self.recording:
            self.stop_record()
        elif self.record_pending:
            self.cancel_record_start()
        else:
            self.start_record()

    def record_delay(self):
        try:
            return min(30.0, max(0.0, float(self.settings.get("game", {}).get("record_delay", 0))))
        except (TypeError, ValueError):
            return 0.0

    def cancel_record_start(self):
        if not self.record_pending:
            return
        self.record_pending = False
        self.rec_btn.configure(text=f"Record  {self.hk('record')}", fg_color=ACCENT,
                               hover_color="#2563eb")
        self.log("Recording cancelled")

    def delayed_record(self, delay):
        end = time.time() + delay
        self.rec_countdown_end = end
        while time.time() < end:
            if not self.record_pending:
                return
            time.sleep(0.1)
        if self.record_pending:
            self.cmd_q.put("record_begin")

    def begin_record(self):
        if not self.record_pending:
            return
        self.record_pending = False
        self.start_record(countdown=False)

    def start_record(self, countdown=True):
        if self.state_name != "idle" or self.start_pending:
            self.log("Stop the macro before recording")
            return
        if pk is None:
            self.log("pynput missing: pip install pynput")
            return
        delay = self.record_delay()
        if countdown and delay > 0.05:
            self.record_pending = True
            self.rec_btn.configure(text=f"Cancel  {self.hk('record')}", fg_color=RED,
                                   hover_color="#dc2626")
            self.log(f"Recording starts in {delay:g}s. Press {self.hk('record')} to cancel.")
            threading.Thread(target=self.delayed_record, args=(delay,), daemon=True).start()
            return
        self.rec_events = []
        self.rec_held = set()
        self.rec_mouse_held = set()
        self.rec_t0 = time.time()
        self.rel_acc = [0, 0, 0.0]
        self.recording = True
        self.rec_btn.configure(text=f"Stop recording  {self.hk('record')}", fg_color=RED,
                               hover_color="#dc2626")
        self.log("Recording started")
        self.play("rec_start")

    def stop_record(self):
        if not self.recording:
            return
        self.recording = False
        self.play("rec_stop")
        self.flush_rel()
        end_t = round(time.time() - self.rec_t0, 3)
        for k in list(self.rec_held):
            self.rec_events.append({"t": end_t, "type": "key_up", "key": k})
        l, t, w, h, found = game_rect()
        evs = list(self.rec_events)
        self.rec_btn.configure(text=f"Record  {self.hk('record')}", fg_color=ACCENT,
                               hover_color="#2563eb")
        if not evs:
            self.log("Nothing recorded")
            return
        shift = evs[0]["t"]
        for ev in evs:
            ev["t"] = round(ev["t"] - shift, 3)
        length = round(max(end_t - shift, evs[-1]["t"]), 3)
        macro, err = self.validate_macro({"ref_w": w, "ref_h": h, "window_found": found,
                                          "events": evs, "length": length})
        if macro is None:
            self.log(f"Recording not saved: {err}")
            return
        names = {n.lower() for n in self.list_macros()}
        i = 1
        while f"macro {i}" in names:
            i += 1
        name = f"Macro {i}"
        try:
            self.write_macro(name, macro)
        except OSError as e:
            self.log(f"Could not save macro: {e}")
            return
        self.set_active(name)
        self.log(f"Recorded '{name}': {len(macro['events'])} events "
                 f"({macro['duration']:.1f}s). Use Rename to name it.")

    def raw_move(self, dx, dy):
        """Called from the raw-input thread for every mouse movement."""
        if not self.recording or self.settings.get("move_mode", "raw") != "raw":
            return
        self.rel_acc[0] += dx
        self.rel_acc[1] += dy
        now = time.time()
        if now - self.rel_acc[2] >= RAW_INTERVAL:
            self.flush_rel(now)

    def flush_rel(self, now=None):
        now = now or time.time()
        ax, ay = self.rel_acc[0], self.rel_acc[1]
        if ax or ay:
            self.rec_events.append({"t": round(now - self.rec_t0, 3), "type": "mouse_rel",
                                    "dx": ax, "dy": ay})
        self.rel_acc[0] = self.rel_acc[1] = 0
        self.rel_acc[2] = now

    def rec_add(self, ev):
        ev["t"] = round(time.time() - self.rec_t0, 3)
        self.rec_events.append(ev)

    # ================= global input listeners =================
    def start_listeners(self):
        if pk is None:
            self.log("pynput not installed: run  python -m pip install pynput")
            return
        pressed_hot = set()
        last_fire = {}

        def fire(name):
            """Run a hotkey once. Both the keyboard hook and the backup poller below call this,
            so a key that one of them misses still works, and one press never fires twice."""
            cmd = self.hot.get(name)
            now = time.time()
            if not cmd or now - last_fire.get(name, 0) < 0.4:
                return False
            last_fire[name] = now
            self.cmd_q.put(cmd)
            return True

        def poll_hotkeys():
            # Windows can silently drop a keyboard hook (a slow moment, a game grabbing input,
            # another program's hook) and a lost key-release left the old code thinking the key
            # was still held. Reading the key state directly can't miss a press.
            was = {}
            while True:
                time.sleep(0.02)
                try:
                    if self.capturing:
                        continue
                    for name in list(self.hot):
                        if not (name and name[0] == "f" and name[1:].isdigit() and 1 <= int(name[1:]) <= 12):
                            continue
                        down = bool(user32.GetAsyncKeyState(0x6F + int(name[1:])) & 0x8000)
                        if down and not was.get(name):
                            fire(name)
                        was[name] = down
                except Exception:
                    pass

        threading.Thread(target=poll_hotkeys, daemon=True).start()

        def on_press(key):
            name = key_name(key)
            if self.capturing:                       # Settings page: waiting for a new hotkey
                self.cmd_q.put(("capture", name))
                return
            cmd = self.hot.get(name) if name else None
            if cmd:
                if name not in pressed_hot:
                    pressed_hot.add(name)
                    fire(name)
                return
            if not self.recording:
                return
            name = self.fix_key(name)
            if name and name not in BLOCKED_KEYS and name not in self.rec_held:
                self.rec_held.add(name)
                self.rec_add({"type": "key_down", "key": name})

        def on_release(key):
            name = key_name(key)
            if name in pressed_hot:
                pressed_hot.discard(name)
                return
            if not self.recording:
                return
            name = self.fix_key(name)
            if name and name in self.rec_held:
                self.rec_held.discard(name)
                self.rec_add({"type": "key_up", "key": name})

        def on_click(x, y, button, pressed):
            if not self.recording:
                return
            if over_own_window(x, y):
                return  # ignore clicks on this app's own window
            l, t, w, h, _ = game_rect()
            if w <= 0 or h <= 0:
                return
            fx, fy = (x - l) / w, (y - t) / h
            if not (0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0):
                return  # outside the game window
            self.rec_add({"type": "mouse_down" if pressed else "mouse_up",
                          "x": round(fx, 5), "y": round(fy, 5),
                          "button": button.name if button.name in ("left", "right", "middle")
                          else "left"})

        last_move = [0.0, -9999, -9999]

        def on_move(x, y):
            if not self.recording or self.settings.get("move_mode", "raw") != "cursor":
                return
            now = time.time()
            if now - last_move[0] < MOVE_INTERVAL:
                return
            if abs(x - last_move[1]) + abs(y - last_move[2]) < 3:
                return  # hasn't really moved
            if over_own_window(x, y):
                return  # over this app's own window
            l, t, w, h, _ = game_rect()
            if w <= 0 or h <= 0:
                return
            fx, fy = (x - l) / w, (y - t) / h
            if not (0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0):
                return  # outside the game window
            last_move[:] = [now, x, y]
            self.rec_add({"type": "mouse_move", "x": round(fx, 5), "y": round(fy, 5)})

        self.kb_listener = pk.Listener(on_press=on_press, on_release=on_release)
        self.ms_listener = pm.Listener(on_click=on_click, on_move=on_move)
        self.kb_listener.daemon = True
        self.ms_listener.daemon = True
        self.kb_listener.start()
        self.ms_listener.start()
        start_raw_mouse(self.raw_move,
                        lambda m: self.log(f"Raw mouse input unavailable: {m}"))

    def poll_cmds(self):
        # one failing command must never stop this loop: it is what runs every hotkey, so an
        # error inside stop() used to leave every shortcut dead until the program was restarted
        while True:
            try:
                cmd = self.cmd_q.get_nowait()
            except Empty:
                break
            try:
                if isinstance(cmd, tuple):
                    self.finish_capture(cmd[1])
                    continue
                {"start": self.start, "pause": self.toggle_pause,
                 "stop": self.stop, "record": self.toggle_record, "overlay": self.toggle_overlay,
                 "begin": self.begin_session, "record_begin": self.begin_record,
                 "tray_show": self.tray_show,
                 "tray_quit": self.on_close}[cmd]()
            except Exception as e:
                try:
                    self.log(f"Shortcut '{cmd}' hit an error: {type(e).__name__}: {e}")
                except Exception:
                    pass
        self.after(50, self.poll_cmds)

    # ================= drawing =================
    def draw_ring(self, pct):
        c = self.ring
        c.delete("all")
        c.create_arc(8, 8, 88, 88, start=0, extent=359.9, style="arc", outline=PANEL2, width=9)
        if pct > 0:
            c.create_arc(8, 8, 88, 88, start=90, extent=-min(359.9, 360 * pct),
                         style="arc", outline=ACCENT, width=9)
        c.create_text(48, 48, text=f"{pct * 100:.0f}%", fill=TEXT, font=(FONT, 16, "bold"))

    def draw_chart(self):
        data = self.s["clears"][-40:]
        c = self.chart
        w, h = c.winfo_width(), c.winfo_height()
        sig = (len(self.s["clears"]), w, h)
        if sig == self.chart_sig:
            return
        self.chart_sig = sig
        c.delete("all")
        if len(data) < 2:
            c.create_text(w / 2, h / 2, text="Waiting for completed runs...",
                          fill=MUTED, font=(FONT, 12))
            return
        pl, pr, pt, pb = 44, 14, 12, 22
        lo, hi = min(data), max(data)
        if hi - lo < 1:
            hi = lo + 1
        n = len(data)

        def xy(i, v):
            return (pl + i * (w - pl - pr) / (n - 1), pt + (hi - v) / (hi - lo) * (h - pt - pb))

        for v in (hi, (hi + lo) / 2, lo):
            _, y = xy(0, v)
            c.create_line(pl, y, w - pr, y, fill=BORDER)
            c.create_text(pl - 6, y, text=f"{v:.0f}s", fill=MUTED, anchor="e", font=(FONT, 9))
        _, my = xy(0, statistics.median(data))
        c.create_line(pl, my, w - pr, my, fill=ACCENT_HI, dash=(4, 4))
        pts = [xy(i, v) for i, v in enumerate(data)]
        c.create_line(*[p for q in pts for p in q], fill=ACCENT, width=2, smooth=True)
        for x, y in pts:
            c.create_oval(x - 3, y - 3, x + 3, y + 3, fill=ACCENT_HI, outline=PANEL)

    # ================= history =================
    def build_history_shell(self):
        h = self.hist
        h.grid_columnconfigure(0, weight=1)
        h.grid_rowconfigure(1, weight=1)
        top = ctk.CTkFrame(h, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(top, text="History", font=(FONT, 22, "bold")).pack(side="left")
        self.hist_empty_var = ctk.BooleanVar(value=bool(self.settings.get("hist_show_empty", False)))
        ctk.CTkButton(top, text="Clear history", width=100, height=32, corner_radius=10,
                      fg_color=PANEL2, hover_color="#3b1d2a", text_color=RED,
                      command=self.clear_history).pack(side="right")
        ctk.CTkSwitch(top, text="Show empty rewards", variable=self.hist_empty_var,
                      font=(FONT, 12), progress_color=ACCENT,
                      command=self.toggle_hist_empty).pack(side="right", padx=16)
        self.hist_body = ctk.CTkScrollableFrame(h, fg_color="transparent")
        try:
            self.hist_body._parent_canvas.configure(yscrollincrement=8)   # faster wheel scrolling
        except Exception:
            pass
        self.hist_body.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        self.hist_body.grid_columnconfigure(0, weight=1)

    def all_sessions(self):
        sessions = list(self.history["sessions"])
        if self.s["runs"] > 0 and self.state_name != "idle":
            sessions.append(self.session_record())
        return sessions

    def render_history(self):
        ss = self.all_sessions()
        last = ss[-1] if ss else None
        sig = (len(ss), self.hist_limit, bool(self.hist_empty_var.get()),
               (last["won"], last["lost"], round(last["seconds"] / 30),
                sum(last["items"].values())) if last else None)
        if sig == self.hist_sig and self.hist_body.winfo_children():
            return                      # nothing changed since it was last drawn
        self.hist_sig = sig
        for w in self.hist_body.winfo_children():
            w.destroy()
        names = [n for _, n in REWARDS]
        won = sum(x["won"] for x in ss)
        lost = sum(x["lost"] for x in ss)
        games = won + lost

        def kind_games(k):
            return sum(x.get("kinds", {}).get(k, {}).get("won", 0)
                       + x.get("kinds", {}).get(k, {}).get("lost", 0) for x in ss)
        raids, missions = kind_games("raid"), kind_games("mission")

        # A session is all one raid or all missions, so its rewards belong to that kind. Sessions
        # that mixed both, or whose raid couldn't be told, are left out of the odds.
        by_kind = {"female": [], "colossal": [], "mission": []}
        raid_games = {"female": 0, "colossal": 0}
        for x in ss:
            kd = x.get("kinds", {})
            nr = kd.get("raid", {}).get("won", 0) + kd.get("raid", {}).get("lost", 0)
            nm = kd.get("mission", {}).get("won", 0) + kd.get("mission", {}).get("lost", 0)
            rt = session_raid_type(x)
            if rt in raid_games:
                raid_games[rt] += nr
            if nr and not nm and rt:
                by_kind[rt].append(x)
            elif nm and not nr:
                by_kind["mission"].append(x)
        kind_n = {k: sum(x["won"] + x["lost"] for x in v) for k, v in by_kind.items()}

        def odds_in(name, kind):
            """Odds of this reward in female raids, colossal raids or missions ("-" if it can't
            drop there)."""
            src = SOURCE.get(name, "both")
            if kind == "mission":
                if src not in ("both", "mission"):
                    return "-"
            else:
                if src not in ("both", "raid"):
                    return "-"
                only = raid_type_of_item(name)
                if only and only != kind:
                    return "-"
            n = kind_n[kind]
            total = sum(x["items"].get(name, 0) for x in by_kind[kind])
            if not n or not total:
                return "-"
            if is_currency(name):
                return short_num(total / n)
            r = per_run(total, n)
            return r if r.startswith("1 in") else f"{r} per run"

        split = ""
        if raids or missions:
            split = f"{raids} raids · {missions} missions"
        stats = [(str(games), "games", split),
                 (f"{won / games * 100:.0f}%" if games else "-", f"won ({won})", ""),
                 (str(len(ss)), "sessions", ""),
                 (short_num(sum(x["items"].get("Gold", 0) for x in ss)), "gold earned", ""),
                 (short_num(sum(x["items"].get("Gems", 0) for x in ss)), "gems earned", "")]
        row = ctk.CTkFrame(self.hist_body, fg_color="transparent")
        row.grid(row=0, column=0, sticky="ew")
        for i, (big, cap, extra) in enumerate(stats):
            row.grid_columnconfigure(i, weight=1, uniform="h")
            c = self.card(row)
            c.grid(row=0, column=i, padx=4, sticky="nsew")
            ctk.CTkLabel(c, text=big, font=(FONT, 26, "bold"),
                         text_color=ACCENT_HI).pack(anchor="w", padx=16, pady=(12, 0))
            ctk.CTkLabel(c, text=cap, font=(FONT, 12), text_color=MUTED).pack(
                anchor="w", padx=16, pady=(0, 0 if extra else 12))
            if extra:
                ctk.CTkLabel(c, text=extra, font=(FONT, 11), text_color=MUTED, justify="left",
                             anchor="w", wraplength=190).pack(anchor="w", padx=16, pady=(0, 12))

        # ----- rewards, all time: total and odds per game -----
        rc = self.card(self.hist_body)
        rc.grid(row=1, column=0, sticky="ew", pady=10, padx=4)
        rc.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(rc, text="Rewards, all time", font=(FONT, 14, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(12, 6))
        ctk.CTkLabel(rc, text="Total", font=(FONT, 11), text_color=MUTED, width=90,
                     anchor="e").grid(row=0, column=2, padx=8)
        for col, head in ((3, "Female raid odds"), (4, "Colossal raid odds")):
            ctk.CTkLabel(rc, text=head, font=(FONT, 11), text_color=MUTED, width=120,
                         anchor="e").grid(row=0, column=col, padx=8)
        ctk.CTkLabel(rc, text="Mission odds", font=(FONT, 11), text_color=MUTED, width=110,
                     anchor="e").grid(row=0, column=5, padx=(8, 16))
        show_all = bool(self.hist_empty_var.get())
        row_n = 0
        for i, name in enumerate(names):
            total = sum(x["items"].get(name, 0) for x in ss)
            if not total and not show_all:
                continue
            row_n += 1
            if self.icons_small[i]:
                ctk.CTkLabel(rc, text="", image=self.icons_small[i]).grid(
                    row=row_n, column=0, padx=(16, 6), pady=3)
            else:
                ctk.CTkLabel(rc, text="◆", text_color=ACCENT).grid(
                    row=row_n, column=0, padx=(16, 6), pady=3)
            ctk.CTkLabel(rc, text=name, anchor="w").grid(row=row_n, column=1, sticky="w")
            ctk.CTkLabel(rc, text=short_num(total) if is_currency(name) else f"{total:,}",
                         width=90, anchor="e").grid(
                row=row_n, column=2, padx=8)
            ctk.CTkLabel(rc, text=odds_in(name, "female"), width=120, anchor="e",
                         text_color=ACCENT_HI).grid(row=row_n, column=3, padx=8)
            ctk.CTkLabel(rc, text=odds_in(name, "colossal"), width=120, anchor="e",
                         text_color=ACCENT_HI).grid(row=row_n, column=4, padx=8)
            ctk.CTkLabel(rc, text=odds_in(name, "mission"), width=110, anchor="e",
                         text_color=ACCENT_HI).grid(row=row_n, column=5, padx=(8, 16))
        if row_n == 0:
            ctk.CTkLabel(rc, text="No rewards yet.", text_color=MUTED).grid(
                row=1, column=0, columnspan=2, sticky="w", padx=16, pady=4)
            row_n = 1
        ctk.CTkLabel(rc, text="").grid(row=row_n + 1, column=0, pady=2)

        # ----- sessions: what each macro session gained -----
        sc = self.card(self.hist_body)
        sc.grid(row=2, column=0, sticky="ew", pady=(0, 10), padx=4)
        ctk.CTkLabel(sc, text="Sessions", font=(FONT, 14, "bold")).pack(
            anchor="w", padx=16, pady=(12, 6))
        cols = (("Started", 120, "w"), ("Ran", 80, "e"), ("Games", 120, "e"),
                ("Won", 64, "e"), ("Per h", 64, "e"))
        head = ctk.CTkFrame(sc, fg_color="transparent")
        head.pack(fill="x", padx=12)
        for text, wd, an in cols:
            ctk.CTkLabel(head, text=text, width=wd, anchor=an, font=(FONT, 11),
                         text_color=MUTED).pack(side="left", padx=4)
        ctk.CTkLabel(head, text="Items gained", anchor="w", font=(FONT, 11),
                     text_color=MUTED).pack(side="left", padx=(16, 0))
        if not ss:
            ctk.CTkLabel(sc, text=f"No sessions yet. Stop a session ({self.hk('stop')}) to save it here.",
                         text_color=MUTED).pack(anchor="w", padx=16, pady=(6, 14))
        for x in list(reversed(ss))[:self.hist_limit]:
            g = x["won"] + x["lost"]
            hrs = x["seconds"] / 3600
            kr = x.get("kinds", {}).get("raid", {})
            km = x.get("kinds", {}).get("mission", {})
            nr, nm = kr.get("won", 0) + kr.get("lost", 0), km.get("won", 0) + km.get("lost", 0)
            values = (time.strftime("%b %d %H:%M", time.localtime(x["started"])),
                      short_dur(x["seconds"]),
                      f"{g} ({nr}R {nm}M)" if nr + nm else str(g),
                      f"{(x['won'] / g * 100) if g else 0:.0f}%",
                      f"{(x['won'] / hrs) if hrs > 0.01 else 0:.1f}")
            r = ctk.CTkFrame(sc, fg_color=PANEL2, corner_radius=8)
            r.pack(fill="x", padx=12, pady=3)
            r.grid_columnconfigure(1, weight=1)
            if any(x is hs for hs in self.history["sessions"]):
                dbtn = ctk.CTkButton(r, text="✕", width=30, height=26, corner_radius=6,
                                     fg_color="transparent", hover_color="#3b1d2a",
                                     text_color=MUTED, font=(FONT, 12))
                dbtn.configure(command=lambda sess=x, b=dbtn: self.delete_session(sess, b))
                dbtn.grid(row=0, column=2, sticky="ne", padx=(0, 6), pady=6)
            top = ctk.CTkFrame(r, fg_color="transparent")
            top.grid(row=0, column=0, sticky="n")
            for (text, wd, an), val in zip(cols, values):
                ctk.CTkLabel(top, text=val, width=wd, anchor=an).pack(
                    side="left", padx=4, pady=8)
            # the items fill the space to the right of the numbers and wrap, so none are cut off
            cell = ctk.CTkFrame(r, fg_color="transparent")
            cell.grid(row=0, column=1, sticky="ew", padx=(16, 8), pady=(4, 6))
            tiles = []
            for i, name in enumerate(names):
                v = x["items"].get(name, 0)
                if not v:
                    continue
                if self.icons_small[i]:
                    lb = ctk.CTkLabel(cell, text=f" {short_num(v) if is_currency(name) else v}",
                                      image=self.icons_small[i], compound="left", font=(FONT, 12))
                else:
                    lb = ctk.CTkLabel(cell, text=f"{name} {short_num(v) if is_currency(name) else v}",
                                      font=(FONT, 12))
                tiles.append(lb)
            if not tiles:
                ctk.CTkLabel(cell, text="none", text_color=MUTED).grid(row=0, column=0, sticky="w")
            else:
                state = {"cols": 0}

                def relayout(event=None, tiles=tiles, cell=cell, state=state):
                    try:
                        w = cell.winfo_width()
                        if w < 50:
                            return
                        n = max(1, w // 88)
                        if n == state["cols"]:
                            return
                        state["cols"] = n
                        for k, lb in enumerate(tiles):
                            lb.grid(row=k // n, column=k % n, sticky="w", padx=(0, 8), pady=3)
                    except Exception:
                        pass
                cell.bind("<Configure>", relayout)
                relayout()
        if len(ss) > self.hist_limit:
            more = len(ss) - self.hist_limit
            ctk.CTkButton(sc, text=f"Show more ({more} older)", width=170, height=30,
                          corner_radius=8, fg_color=PANEL2, hover_color=BORDER,
                          command=self.show_more_history).pack(pady=(8, 4))
        ctk.CTkLabel(sc, text="").pack(pady=2)

    def delete_session(self, sess, btn):
        """Remove one saved session. The first click asks 'Sure?', a second click within 3s deletes."""
        if getattr(btn, "armed", False):
            self.history["sessions"] = [x for x in self.history["sessions"] if x is not sess]
            self.hist_sig = None
            self.save_history()
            self.render_history()
            return
        btn.armed = True
        btn.configure(text="Sure?", width=50, text_color=RED)

        def disarm():
            try:
                btn.armed = False
                btn.configure(text="✕", width=30, text_color=MUTED)
            except Exception:
                pass
        self.after(3000, disarm)

    def show_more_history(self):
        self.hist_limit += 30
        self.hist_sig = None
        self.render_history()

    def clear_history(self):
        self.history = {"sessions": []}
        self.hist_sig = None
        self.hist_limit = 30
        if self.state_name != "idle":
            # a session is running: restart its counters so it doesn't reappear
            start, rt, locked = self.s["start"], self.s.get("raid_type"), self.s.get("rt_locked")
            self.s = new_session()
            self.s["start"], self.s["raid_type"], self.s["rt_locked"] = start, rt, locked
        self.save_history()
        self.render_history()

    # ================= persistence =================
    def load_history(self):
        try:
            with open(HISTORY_FILE) as f:
                d = json.load(f)
            if isinstance(d.get("sessions"), list):
                names = [n for _, n in REWARDS]
                for sess in d["sessions"]:
                    if isinstance(sess.get("items"), list):  # older format: convert by position
                        sess["items"] = {names[i]: v for i, v in enumerate(sess["items"])
                                         if v and i < len(names)}
                    elif isinstance(sess.get("items"), dict):
                        by_lower = {n.lower(): n for n in names}
                        fixed = {}
                        for k, v in sess["items"].items():
                            k2 = by_lower.get(str(k).lower(), k)
                            fixed[k2] = fixed.get(k2, 0) + v
                        sess["items"] = fixed
                return d
        except Exception:
            pass
        return {"sessions": []}

    def save_history(self):
        try:
            with open(HISTORY_FILE, "w") as f:
                json.dump(self.history, f)
        except Exception:
            pass

    def session_record(self):
        s = self.s
        return {"started": s["start"] or time.time(), "seconds": s["seconds"],
                "runs": s["runs"], "won": s["won"], "lost": s["lost"],
                "kinds": {k: dict(v) for k, v in s["kinds"].items()},
                "raid_type": s.get("raid_type"),
                "items": {n: v for (_, n), v in zip(REWARDS, s["items"]) if v},
                "best": min(s["clears"]) if s["clears"] else None}   # clears under MIN_CLEAR never get in

    # ================= controls =================
    def start(self):
        if self.state_name != "idle" or self.recording or self.start_pending or self.record_pending:
            return
        if not self.macro:
            self.log("No macro selected. Record or import one on the Macro page first.")
            return
        delay = float(self.settings.get("game", {}).get("start_delay", 3))
        if delay > 0.05:
            self.start_pending = True
            self.log(f"Starting in {delay:g}s. Press stop to cancel.")
            threading.Thread(target=self.delayed_start, args=(delay,), daemon=True).start()
            return
        self.begin_session()

    def delayed_start(self, delay):
        end = time.time() + delay
        self.countdown_end = end
        while time.time() < end:
            if not self.start_pending:
                return
            self.step_title = "Get ready"
            self.step_detail = f"Starting in {max(0, end - time.time()):.0f}s"
            time.sleep(0.1)
        if self.start_pending:
            self.cmd_q.put("begin")

    def begin_session(self):
        self.start_pending = False
        self.s = new_session()
        self.s["start"] = time.time()
        # the macro's name is a first guess; the first raid-only reward then settles it
        self.s["raid_type"] = raid_type_of_macro(self.settings.get("active_macro"))
        self.since_result, self.gaps, self.stuck_sent = 0.0, [], False
        self.hourly_sent = 0
        self.chart_sig = None
        self.stop_flag.clear()
        self.pause_flag.clear()
        self.state_name = "running"
        self.log(f"Session started (macro: {self.macro_name})")
        self.play("start")
        threading.Thread(target=self.run_loop, daemon=True).start()
        self.detect_thread = threading.Thread(target=self.detect_loop, daemon=True)
        self.detect_thread.start()

    def toggle_pause(self):
        if self.state_name == "running":
            self.state_name = "paused"
            self.pause_flag.set()
            self.log("Paused")
            self.play("pause")
        elif self.state_name == "paused":
            self.state_name = "running"
            self.pause_flag.clear()
            self.log("Resumed")

    def stop(self):
        if self.record_pending:
            self.cancel_record_start()
            return
        if self.start_pending:
            self.start_pending = False
            self.step_title, self.step_detail = "Idle", self.idle_text()
            self.log("Start cancelled")
            return
        if self.state_name == "idle":
            return
        self.stop_flag.set()
        self.pause_flag.clear()
        # a result screen that showed up just as you pressed stop is still being counted: give it
        # a moment so it lands in this session's history instead of being lost
        t = getattr(self, "detect_thread", None)
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        self.state_name = "idle"
        self.clock_text = ""
        self.progress_val = 0.0
        self.step_count_text = ""
        self.step_title, self.step_detail = "Idle", self.idle_text()
        if self.s["runs"] > 0:
            self.history["sessions"].append(self.session_record())
            self.save_history()
            self.send_summary()
        self.log("Session stopped")
        self.play("stop")

    def on_close(self):
        self.closing = True
        self.stop()
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        self.stop_record()
        for name in ("kb_listener", "ms_listener"):
            try:
                getattr(self, name).stop()
            except Exception:
                pass
        self.destroy()

    # ================= playback =================
    def sleep_check(self, seconds):
        """Wait while honouring pause/stop. Returns False if stopped."""
        remaining = seconds
        last = time.time()
        while remaining > 0:
            if self.stop_flag.is_set():
                return False
            now = time.time()
            if not self.pause_flag.is_set():
                remaining -= now - last
            last = now
            time.sleep(0.01)
        return not self.stop_flag.is_set()

    def find_button(self, images, timeout, ref_h, quiet=False):
        """Watch the game window for a button (any of the pictures in `images`, each as
        [file, dx, dy]; dx, dy = where the button's centre is from the picture's centre, in the
        picture's own pixels) and return the button's centre in screen coordinates, or None
        after `timeout` seconds. Works at any window size."""
        tpls = []
        for name, dx, dy in images:
            tpl = cv2.imread(img_path(name), cv2.IMREAD_GRAYSCALE)
            if tpl is not None:
                tpls.append((name, tpl, dx, dy))
        if not tpls:
            self.log("No find-and-click picture found in the images folder")
            return None
        t_start = time.time()
        end, tries, top, last_shot, win = t_start + timeout, 0, 0.0, None, (0, 0)
        try:
            with mss.mss() as sct:
                while time.time() < end and not self.stop_flag.is_set():
                    l, t, w, h, _ = game_rect()
                    shot = np.array(sct.grab({"left": l, "top": t, "width": w, "height": h}))
                    last_shot, win = shot, (w, h)
                    y0 = int(h * 0.55)              # the button is in the lower part of the window
                    reg = cv2.cvtColor(shot[y0:], cv2.COLOR_BGRA2GRAY)
                    est = h / ref_h
                    if tries % 4 == 3:              # now and then look at every size
                        scales = [0.35 * 1.06 ** k for k in range(28)]
                    else:
                        scales = [est * 1.06 ** k for k in range(-4, 5)]
                    best = (0.0, None, "")
                    for name, tpl, dx, dy in tpls:
                        for sc in scales:
                            tt = cv2.resize(tpl, None, fx=sc, fy=sc,
                                            interpolation=cv2.INTER_AREA if sc < 1 else cv2.INTER_LINEAR)
                            if (tt.shape[0] < 8 or tt.shape[0] >= reg.shape[0]
                                    or tt.shape[1] >= reg.shape[1]):
                                continue
                            _, m, _, loc = cv2.minMaxLoc(
                                cv2.matchTemplate(reg, tt, cv2.TM_CCOEFF_NORMED))
                            if m > best[0]:
                                cx = l + loc[0] + tt.shape[1] / 2 + dx * sc
                                cy = t + y0 + loc[1] + tt.shape[0] / 2 + dy * sc
                                best = (m, (int(cx), int(cy)), name)
                    top = max(top, best[0])
                    if best[0] >= 0.72:
                        if not quiet:
                            self.log(f"{best[2]} matched {best[0]:.2f} after "
                                 f"{time.time() - t_start:.1f}s ({tries + 1} looks)")
                        return best[1]
                    tries += 1
                    time.sleep(0.2)
        except Exception as e:
            self.log(f"Button search failed: {e}")
        if quiet:
            return None
        self.log(f"Button not seen in {time.time() - t_start:.1f}s, best match {top:.2f} "
                 f"(needs 0.72), game window {win[0]}x{win[1]}")
        try:        # keep what the program saw, so a bad match can be looked at
            if last_shot is not None:
                cv2.imwrite("find_debug.png", cv2.cvtColor(last_shot, cv2.COLOR_BGRA2BGR))
                self.log("Saved what it saw to find_debug.png (next to the program)")
        except Exception:
            pass
        return None

    def play_macro(self):
        events = self.macro["events"]
        total = max(self.macro.get("duration", 0), 0.01)
        held_keys, held_mouse = set(), set()
        down_at = {}
        self.step_title = "Playing macro"
        state = focus_game()        # keys only reach Roblox while it is the front window
        if state == "moved":
            self.log("Roblox wasn't in front, brought it to the front")
        elif state == "failed":
            self.log("Could not bring Roblox to the front: click on it, or keys may not register")
        play_t, last = 0.0, time.time()
        # a macro recorded on a bigger or smaller screen: pointer moves made while the game shows
        # its cursor (menus) are stretched to fit this screen; camera turns are left alone
        _, _, _, cur_h, _ = game_rect()
        ref_h = self.macro.get("ref_h") or 0
        move_scale = (cur_h / ref_h) if ref_h and cur_h and 0.3 < cur_h / ref_h < 3 else 1.0
        if abs(move_scale - 1.0) > 0.02:
            self.log(f"Macro was recorded at {self.macro.get('ref_w')}x{ref_h}, this screen is "
                     f"{game_rect()[2]}x{cur_h}: menu cursor moves scaled x{move_scale:.2f}")
        rem = [0.0, 0.0]
        path_n = [0, 0]
        miss_logged = [0]

        def place_cursor(x, y):
            """Put the cursor on (x, y) and make sure it stays there. Mouse moves we sent a
            moment ago may still be queued in Windows and push it off, so place it, wait, check,
            and repeat until it holds."""
            pos = None
            for attempt in range(8):
                mouse_move(x, y)
                time.sleep(0.03 if attempt else 0.025)
                pos = cursor_pos()
                if not pos or (abs(pos[0] - x) <= 2 and abs(pos[1] - y) <= 2):
                    return True, pos
            return False, pos

        def clock(x):
            x = int(x)
            return f"{x // 60}:{x % 60:02d}"

        def tick():
            # the bar follows the time of the macro, not the number of events
            self.progress_val = min(1.0, play_t / total)
            self.clock_text = f"{clock(play_t)} / {clock(total)}"
            self.step_detail = self.clock_text

        try:
            for i, ev in enumerate(events):
                while play_t < ev["t"]:
                    if self.stop_flag.is_set():
                        return False
                    now = time.time()
                    if not self.pause_flag.is_set():
                        play_t += now - last
                    last = now
                    tick()
                    time.sleep(0.003)
                if self.stop_flag.is_set():
                    return False
                self.step_count_text = f"Event {i + 1} of {len(events)}"
                tick()
                typ = ev["type"]
                if typ == "key_down":
                    kk = self.fix_key(ev["key"])
                    pydirectinput.keyDown(kk)
                    held_keys.add(kk)
                    down_at[kk] = time.time()
                elif typ == "key_up":
                    kk = self.fix_key(ev["key"])
                    short = 0.03 - (time.time() - down_at.get(kk, 0.0))
                    if 0 < short < 0.03:        # a tap too quick for the game to notice
                        time.sleep(short)
                    pydirectinput.keyUp(kk)
                    held_keys.discard(kk)
                elif typ == "mouse_rel":
                    dx, dy = ev["dx"], ev["dy"]
                    pos = cursor_pos() if cursor_visible() else None
                    if pos:
                        # the pointer is showing (menus, chests): put it at exactly where the
                        # recording had it, whatever this PC's pointer speed or acceleration is
                        fx, fy = dx * move_scale + rem[0], dy * move_scale + rem[1]
                        ix, iy = int(round(fx)), int(round(fy))
                        rem[0], rem[1] = fx - ix, fy - iy
                        if ix or iy:
                            mouse_move(pos[0] + ix, pos[1] + iy)
                        path_n[0] += 1
                    else:
                        mouse_move_rel(dx, dy)          # the camera: the game reads the movement
                        path_n[1] += 1
                elif typ == "mouse_move":
                    l, t, w, h, _ = game_rect()
                    mouse_move(int(l + ev["x"] * w), int(t + ev["y"] * h))
                elif typ == "click_image":
                    # wait for the button to show up, find it wherever it is on this screen, click
                    # it, and keep clicking until it is gone; if it can't be found at all the saved
                    # position is clicked instead
                    l, t, w, h, _ = game_rect()
                    spot = self.find_button(ev["images"], ev["timeout"], ref_h or 1440)
                    if spot:
                        self.log(f"Clicking the button at {spot[0]},{spot[1]}")
                    else:
                        spot = (int(l + ev["x"] * w), int(t + ev["y"] * h))
                        self.log("Could not find the button on screen, clicked the saved "
                                 "position instead")
                    for rnd in range(6 if spot else 1):
                        x, y = spot
                        place_cursor(x, y)
                        # the game only treats a click as a press on the button once it has seen
                        # the pointer arrive on it, which takes a moment on a slower PC
                        mouse_move(x + 3, y)
                        time.sleep(0.06)
                        mouse_move(x, y)
                        time.sleep(0.15)
                        for _ in range(ev["clicks"]):
                            if self.stop_flag.is_set():
                                return False
                            mouse_button(ev["button"], True)
                            held_mouse.add(ev["button"])
                            time.sleep(0.06)
                            mouse_button(ev["button"], False)
                            held_mouse.discard(ev["button"])
                            time.sleep(ev["gap"])
                        again = self.find_button(ev["images"], 1.0, ref_h or 1440, quiet=True)
                        if not again:
                            break               # the button is gone: it worked
                        if rnd < 5:
                            self.log(f"The button is still there, clicking again ({rnd + 2}/6)")
                        spot = again
                    play_t = max(play_t, ev["t"] + ev["span"])      # the clicks replace this stretch
                    last = time.time()
                else:
                    l, t, w, h, _ = game_rect()
                    x, y = int(l + ev["x"] * w), int(t + ev["y"] * h)
                    on_target, pos = place_cursor(x, y)
                    if not on_target and typ == "mouse_down" and miss_logged[0] < 5:
                        miss_logged[0] += 1
                        self.log(f"Click not on target after 8 tries: wanted {x},{y} but the "
                                 f"cursor is at {pos[0]},{pos[1]}")
                    if typ == "mouse_down":
                        mouse_button(ev["button"], True)
                        held_mouse.add(ev["button"])
                    else:
                        mouse_button(ev["button"], False)
                        held_mouse.discard(ev["button"])
            while play_t < total:   # wait out the time after the last event
                if self.stop_flag.is_set():
                    return False
                now = time.time()
                if not self.pause_flag.is_set():
                    play_t += now - last
                last = now
                tick()
                time.sleep(0.003)
            play_t = total
            tick()
            if sum(path_n) and self.s["runs"] <= 2:
                self.log(f"Mouse path: {path_n[0]} moves placed exactly (pointer showing), "
                         f"{path_n[1]} sent as camera movement")
            return True
        finally:
            for k in held_keys:
                try:
                    pydirectinput.keyUp(k)
                except Exception:
                    pass
            for b in held_mouse:
                try:
                    mouse_button(b, False)
                except Exception:
                    pass

    def play_steps(self):
        n = len(STEPS)
        for i, (name, detail, key, mode, secs) in enumerate(STEPS):
            if self.stop_flag.is_set():
                return False
            self.step_title, self.step_detail = name, detail
            self.step_count_text = f"Step {i + 1} of {n}"
            self.progress_val = (i + 1) / n
            if mode == "once":
                pydirectinput.press(key)
                if not self.sleep_check(secs):
                    return False
            else:
                end = secs
                while end > 0:
                    if self.stop_flag.is_set():
                        return False
                    if not self.pause_flag.is_set():
                        pydirectinput.press(key)
                        end -= 0.05
                    time.sleep(0.05)
        return True

    def has_win_image(self):
        return any(os.path.exists(img_path(f)) for f in WIN_IMAGES)

    def run_loop(self):
        while not self.stop_flag.is_set():
            self.s["runs"] += 1
            self.raid_time = 0.0
            self.log(f"Run {self.s['runs']} started")
            results_before = self.s["won"] + self.s["lost"]
            ok = self.play_macro() if self.macro else self.play_steps()
            if not ok:
                return
            # a slower PC can show the result screen after the macro has finished: if result
            # screens have been recognised before, wait (up to 3s) for this run's, so its
            # rewards are counted in this run and not the next one
            if (self.has_win_image() and results_before > 0
                    and self.s["won"] + self.s["lost"] == results_before):
                self.step_title, self.step_detail = "Waiting for the result screen", "up to 3s"
                waited = 0.0
                while (waited < 3 and self.s["won"] + self.s["lost"] == results_before
                       and not self.stop_flag.is_set()):
                    if not self.sleep_check(0.5):
                        return
                    waited += 0.5
                if self.s["won"] + self.s["lost"] == results_before:
                    self.log("No result screen after 3s, starting the next run anyway")
            if not self.has_win_image():   # no win screenshot: assume a finished loop is a win
                self.s["won"] += 1
                if self.raid_time >= MIN_CLEAR:
                    self.s["clears"].append(round(self.raid_time, 1))
            self.log(f"Run {self.s['runs']} finished in {self.raid_time:.0f}s")
            self.step_count_text = ""
            self.clock_text = ""
            self.step_title, self.step_detail = "Between runs", f"Waiting {LOOP_GAP:.1f}s"
            if not self.sleep_check(LOOP_GAP):
                return

    # ================= detection =================
    def get_ocr(self):
        if not OCR_ENABLED:
            return None
        if self.ocr is None and not self.ocr_failed:
            try:
                from rapidocr_onnxruntime import RapidOCR
                self.ocr = RapidOCR()
                self.log("Number reading ready")
            except Exception:
                self.ocr_failed = True
                self.log("Number reading unavailable: python -m pip install rapidocr-onnxruntime."
                         " Counting 1 per drop instead.")
        return self.ocr

    def read_counts(self, frame, boxes, retry=None):
        """Read the stack number next to each matched tile.
        frame: BGRA screenshot. boxes: [(x, y, w, h)] of the matched icons.
        retry: one True/False per box, True where an unread number may be tried again on its own
        (only gold, exp and gems: the others could mistake their artwork for a number).
        Returns a list the same length: an int, or None if the number couldn't be read."""
        out = [None] * len(boxes)
        self.count_raw = [None] * len(boxes)         # the text each number was read from
        ocr = self.get_ocr()
        if ocr is None or not boxes:
            return out
        try:
            H, W = frame.shape[:2]
            x0 = max(0, int(min(x - 0.3 * tw for x, y, tw, th in boxes)))
            y0 = max(0, int(min(y - 0.3 * th for x, y, tw, th in boxes)))
            x1 = min(W, int(max(x + 2.0 * tw for x, y, tw, th in boxes)))
            y1 = min(H, int(max(y + 2.0 * th for x, y, tw, th in boxes)))
            crop = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGRA2BGR)
            biggest = max(crop.shape[:2])
            up = 3 if biggest < 500 else 2 if biggest < 1000 else 1
            if up > 1:
                crop = cv2.resize(crop, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
            result, _ = ocr(crop)
            tokens = []
            for item in result or []:
                pts, text = item[0], str(item[1])
                xs_ = [pt[0] for pt in pts]
                cy = y0 + sum(pt[1] for pt in pts) / 4 / up
                pieces = text.split()
                if len(pieces) > 1 and all(len(pc) <= 2 for pc in pieces):
                    # two stack numbers from neighbouring tiles read as one: keep them apart
                    for k, pc in enumerate(pieces):
                        val = parse_count(pc)
                        if val is not None:
                            cx = x0 + (min(xs_) + (k + 0.5) / len(pieces)
                                       * (max(xs_) - min(xs_))) / up
                            tokens.append((val, cx, cy, pc))
                    continue
                val = parse_count(text)
                if val is None:
                    continue
                if val == 9 and text.strip().lstrip("xX×") == "9":
                    # a lone 9 with no loop in it is really the game's 3
                    try:
                        gx0, gx1 = int(min(xs_)) - 2, int(max(xs_)) + 2
                        gy0 = int(min(pt[1] for pt in pts)) - 2
                        gy1 = int(max(pt[1] for pt in pts)) + 2
                        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)[max(0, gy0):gy1, max(0, gx0):gx1]
                        if glyph_holes(gray) == 0:
                            val = 3
                            self.log("A 9 had no loop in it, counted as 3")
                    except Exception:
                        pass
                cx = x0 + sum(xs_) / 4 / up
                tokens.append((val, cx, cy, text))
            # the count sits at the bottom of its tile, so only text below the icon's middle
            # can be it: the picture itself (a ring, a scribble) is sometimes read as a number
            pairs = []
            for bi, (x, y, tw, th) in enumerate(boxes):
                gx, gy = x + tw / 2, y + th / 2
                for ti, (val, cx, cy, _raw) in enumerate(tokens):
                    if cx < gx - 0.1 * tw or cy < gy + 0.2 * th:
                        continue
                    d = ((cx - gx) ** 2 + (cy - gy) ** 2) ** 0.5
                    if d <= 1.4 * max(tw, th):
                        pairs.append((d, bi, ti))
            used_b, used_t = set(), set()
            for d, bi, ti in sorted(pairs):
                if bi in used_b or ti in used_t:
                    continue
                out[bi] = tokens[ti][0]
                self.count_raw[bi] = tokens[ti][3]
                used_b.add(bi)
                used_t.add(ti)
            # a number the big pass missed (blurry text on low graphics, or a neighbouring tile's
            # text in the way): read that tile's number strip on its own, a few ways
            for bi, (x, y, tw, th) in enumerate(boxes):
                if out[bi] is not None or not (retry and retry[bi]):
                    continue
                val, raw = self.read_one_count(frame, x, y, tw, th, ocr)
                if val is not None:
                    out[bi] = val
                    self.count_raw[bi] = raw
        except Exception as e:
            self.log(f"Number reading failed: {e}")
        return out

    def is_green_tile(self, frame, box):
        """True if this reward tile has the green frame (the second EXP tile, which isn't counted)."""
        try:
            x, y, tw, th = [int(v) for v in box]
            H, W = frame.shape[:2]
            reg = frame[max(0, y + th // 2):min(H, y + th), max(0, x):min(W, x + tw), :3]
            if reg.size == 0:
                return False
            hsv = cv2.cvtColor(np.ascontiguousarray(reg), cv2.COLOR_BGR2HSV)
            green = (hsv[..., 0] >= 40) & (hsv[..., 0] <= 85) & (hsv[..., 1] > 70) & (hsv[..., 2] > 60)
            return float(green.mean()) > 0.05
        except Exception:
            return False

    def save_unrecognised(self, frame, roi_box, h, found, seen_sigs):
        """For making new reward images: save a picture of every reward tile on this result screen,
        recognised or not. A tile that looks like one already saved is skipped."""
        if not seen_sigs:           # pictures saved earlier (this run or before)
            try:
                for fn in os.listdir(UNRECOGNISED_DIR):
                    im = cv2.imread(os.path.join(UNRECOGNISED_DIR, fn), cv2.IMREAD_COLOR)
                    if im is not None:
                        seen_sigs.append(tile_sig(im))
            except OSError:
                pass
        region, ox, oy = frame, 0, 0
        if roi_box:
            rx0, ry0, rx1, ry1 = [int(v) for v in roi_box]
            region, ox, oy = frame[ry0:ry1, rx0:rx1], rx0, ry0
        saved = 0
        stamp = time.strftime("%H%M%S")
        for tx, ty, ts in find_tiles(region, h):
            crop = frame[oy + ty:oy + ty + ts, ox + tx:ox + tx + ts, :3]
            if crop.shape[0] < ts or crop.shape[1] < ts:
                continue
            sig = tile_sig(crop)
            if any(float(np.abs(sig - o).mean()) < 3.5 for o in seen_sigs):
                continue
            seen_sigs.append(sig)
            os.makedirs(UNRECOGNISED_DIR, exist_ok=True)
            saved += 1
            cv2.imwrite(os.path.join(UNRECOGNISED_DIR, f"{stamp}_{saved}.png"), np.ascontiguousarray(crop))
        if saved:
            self.log(f"Saved {saved} new tile(s) to the {UNRECOGNISED_DIR} folder")

    def set_save_unrecognised(self):
        self.settings["save_unrecognised"] = bool(self.save_tiles_var.get())
        self.save_settings()

    def read_one_count(self, frame, x, y, tw, th, ocr):
        """Read the number along the bottom of one tile. Returns (value, text) or (None, None)."""
        try:
            H, W = frame.shape[:2]
            # the box can be just the lettering of the icon (EXP), so work from the whole tile: it is
            # about 6.7% of the window height and the icon sits at its middle. The number is along
            # the bottom, above the frame line.
            T = max(tw, th, 0.0674 * H)
            cx, cy = x + tw / 2, y + th / 2
            x0, x1 = max(0, int(cx - 0.46 * T)), min(W, int(cx + 0.46 * T))
            y0, y1 = max(0, int(cy + 0.17 * T)), min(H, int(cy + 0.47 * T))
            strip = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGRA2BGR)
            if strip.size == 0:
                return None, None
            up = max(2, int(round(160 / max(1, strip.shape[0]))))
            big = cv2.resize(strip, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
            gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
            variants = []
            # light digits on a light tile (grey, green): keep only the thin bright strokes, then
            # show them as dark text on white, which the reader copes with best
            k = max(5, int(gray.shape[0] * 0.28) | 1)
            kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            top = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kern)
            top = cv2.normalize(top, None, 0, 255, cv2.NORM_MINMAX)
            variants.append(cv2.cvtColor(cv2.bitwise_not(top), cv2.COLOR_GRAY2BGR))
            _, tb = cv2.threshold(top, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            variants.append(cv2.cvtColor(cv2.bitwise_not(tb), cv2.COLOR_GRAY2BGR))
            loc = cv2.subtract(gray, cv2.GaussianBlur(gray, (0, 0), max(3, gray.shape[0] * 0.2)))
            loc = cv2.normalize(loc, None, 0, 255, cv2.NORM_MINMAX)
            variants.append(cv2.cvtColor(cv2.bitwise_not(loc), cv2.COLOR_GRAY2BGR))
            variants.append(cv2.cvtColor(cv2.bitwise_not(gray), cv2.COLOR_GRAY2BGR))
            variants.append(big)
            _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            variants.append(cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR))
            variants.append(cv2.cvtColor(cv2.bitwise_not(bw), cv2.COLOR_GRAY2BGR))
            for v in variants:
                v = cv2.copyMakeBorder(v, 20, 20, 20, 20, cv2.BORDER_REPLICATE)
                result, _ = ocr(v)
                for item in result or []:
                    text = str(item[1])
                    val = parse_count(text)
                    if val is not None:
                        return val, text
        except Exception:
            pass
        return None, None

    def detect_loop(self):
        def load(p):
            return cv2.imread(img_path(p), cv2.IMREAD_COLOR) if os.path.exists(img_path(p)) else None

        base, mask0, crop_info = [], [], []
        for p, _ in REWARDS:
            img = load(p)
            if img is None:
                base.append(None)
                mask0.append(None)
                crop_info.append((0, 0, 1, 1))
            else:
                c, mk, info = tighten(img)
                base.append(c)
                mask0.append(mk)
                crop_info.append(info)

        def full_box(i, box):
            """The box the whole image would cover (the stack number sits at its corner)."""
            x, y, tw, th = box
            x0, y0, W0, H0 = crop_info[i]
            f = tw / max(1, base[i].shape[1])
            return (x - x0 * f, y - y0 * f, W0 * f, H0 * f)

        base_win = [load(f) for f in WIN_IMAGES]
        base_fail = [load(f) for f in FAIL_IMAGES]
        armed, last_seen, copies = {}, {}, {}
        title_gray = {"w": [cv2.cvtColor(b, cv2.COLOR_BGR2GRAY) for b in base_win if b is not None],
                      "f": [cv2.cvtColor(b, cv2.COLOR_BGR2GRAY) for b in base_fail if b is not None]}
        title_paths = {"w": [f for f, b in zip(WIN_IMAGES, base_win) if b is not None],
                       "f": [f for f, b in zip(FAIL_IMAGES, base_fail) if b is not None]}
        title_idx = {"w": 0, "f": 0}        # which image matched best, to tell a raid from a mission
        last_kind = None
        sticky = {"w": 1.0, "f": 1.0}       # size adjustment that worked last time
        wide_t, last_ambig, rescan_until = 0.0, 0.0, 0.0
        startup = True      # first look at the screen: whatever is already showing isn't counted
        MULTS = (1.0, 0.96, 1.04, 0.92, 1.08, 0.88, 1.12)
        loop_n = 0
        scaled, scaled_for = list(base), [None] * len(base)
        anchors = {i for i, (_, n) in enumerate(REWARDS) if is_currency(n) and base[i] is not None}
        masks = [(None, True)] * len(base)      # (icon pixels, usable) for each scaled template
        warned = set()
        diag_due, diag_done, seen_screen = 0.0, False, 0.0
        save_first, save_last = 0.0, 0.0   # when this result screen was first seen / last checked for new tiles
        seen_sigs = []          # pictures of the unrecognised tiles saved so far (see save_unrecognised)
        learn_scans, learn_next = 0, 0.0   # looks for icons that are a different size to the rest
        if OCR_ENABLED:
            self.get_ocr()

        def rescale(img, f):
            if img is None or 0.98 <= f <= 1.02:
                return img
            hh, ww = img.shape[:2]
            size = (max(1, int(ww * f)), max(1, int(hh * f)))
            return cv2.resize(img, size, interpolation=cv2.INTER_AREA if f < 1
                              else cv2.INTER_LINEAR)

        with mss.mss() as sct:
            while not self.stop_flag.is_set():
                if self.pause_flag.is_set():
                    time.sleep(0.2)
                    continue
                l, t, w, h, _ = game_rect()
                ref_h = self.det.get("ref_h") or (self.macro or {}).get("ref_h") or h
                factor = self.det.get("scale", 1.0) * (h / ref_h if ref_h else 1.0)
                for i, b in enumerate(base):
                    fi = (self.known_icon_scale(REWARDS[i][0], h)
                          or factor * ICON_RATIO.get(REWARDS[i][0], 1.0))    # this icon's own size
                    if scaled_for[i] is None or abs(fi - scaled_for[i]) > 0.01:
                        scaled[i] = rescale(b, fi)
                        scaled_for[i] = fi
                        if scaled[i] is None:
                            masks[i] = (None, True)
                        elif mask0[i] is not None:
                            sh_, sw_ = scaled[i].shape[:2]
                            masks[i] = (cv2.resize(mask0[i].astype(np.uint8), (sw_, sh_),
                                                   interpolation=cv2.INTER_NEAREST).astype(bool), True)
                        else:
                            masks[i] = icon_mask(scaled[i])
                        if not masks[i][1] and i not in warned:
                            warned.add(i)
                            self.log(f"{REWARDS[i][1]}: the image is almost all tile background. "
                                     f"Crop tighter around the icon for reliable detection.")
                try:
                    shot = sct.grab({"left": l, "top": t, "width": w, "height": h})
                except Exception:
                    time.sleep(0.5)
                    continue
                frame = np.array(shot)
                gray = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)

                if self.mask_rects:
                    blank_rects(gray, self.mask_rects, l, t)

                def peaks(tpl, img, ox=0, oy=0):
                    """Every place a template matches in img (not just the best one):
                    ([(score, box)], best score anywhere)."""
                    if tpl is None or img.shape[0] < tpl.shape[0] or img.shape[1] < tpl.shape[1]:
                        return [], 0.0
                    res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
                    th, tw = tpl.shape[:2]
                    out, top = [], None
                    for _ in range(MAX_COPIES):
                        _, best, _, loc = cv2.minMaxLoc(res)
                        if top is None:
                            top = float(best)
                        if best < LOW_THRESHOLD:
                            break
                        out.append((float(best), (loc[0] + ox, loc[1] + oy, tw, th)))
                        res[max(0, loc[1] - th // 2):loc[1] + th // 2 + 1,
                            max(0, loc[0] - tw // 2):loc[0] + tw // 2 + 1] = -1
                    return out, (top or 0.0)

                now = time.time()
                cands = []
                bests = {}
                roi_box = None
                # Step 1: only the gold / exp / gems images are searched over the whole screen.
                # Every result screen shows one of them, so until one turns up nothing else is
                # looked for (about 15x less work while you're mid-mission).
                scan_ids = sorted(anchors) if anchors else range(len(scaled))
                for i in scan_ids:
                    pk_, bests[i] = peaks(scaled[i], gray)
                    for sc_, box in pk_:
                        cands.append((sc_, i, box))
                # Step 2: a result screen is up, so look for every other image, but only on the
                # panel around the tiles that were found
                if anchors and cands:
                    fbs = [full_box(i, b) for _, i, b in cands]
                    atw = max(b[2] for b in fbs)
                    ath = max(b[3] for b in fbs)
                    H_, W_ = gray.shape[:2]
                    rx0 = max(0, int(min(b[0] for b in fbs) - 14 * atw))
                    rx1 = min(W_, int(max(b[0] + b[2] for b in fbs) + 14 * atw))
                    ry0 = max(0, int(min(b[1] for b in fbs) - 2 * ath))
                    ry1 = min(H_, int(max(b[1] + b[3] for b in fbs) + 10 * ath))
                    roi = gray[ry0:ry1, rx0:rx1]
                    roi_box = (rx0, ry0, rx1, ry1)
                    for i, tpl in enumerate(scaled):
                        if i in anchors:
                            continue
                        pk_, bests[i] = peaks(tpl, roi, rx0, ry0)
                        for sc_, box in pk_:
                            cands.append((sc_, i, box))
                # one tile = one item: the best match wins, and a loose match in a clearly
                # different colour (a red star matching an orange one) is thrown out
                cands.sort(key=lambda c: -c[0])
                found = {}
                taken = []
                why = {}
                for sc_, i, (x, y, tw, th) in cands:
                    cx, cy = x + tw / 2, y + th / 2
                    if any(abs(cx - ox) < 0.6 * max(tw, otw) and abs(cy - oy) < 0.6 * max(th, oth)
                           for ox, oy, otw, oth in taken):
                        continue
                    region = gray[y:y + th, x:x + tw]
                    if sc_ < 0.95 and hue_differs(base[i], region):
                        why[i] = f"{sc_:.2f} but the colour is different"
                        continue            # not a near-perfect match and the wrong colour
                    mk, usable = masks[i]
                    if sc_ < THRESHOLD and not usable:
                        why[i] = f"{sc_:.2f}, under {THRESHOLD} and image has no clear icon"
                        continue
                    if usable:
                        if not icon_agrees(scaled[i], mk, region):
                            why[i] = f"{sc_:.2f} but the icon itself didn't match"
                            continue        # the background matched, the icon itself didn't
                    elif sc_ < 0.97:
                        why[i] = f"{sc_:.2f}, image is mostly tile background (needs 0.97)"
                        continue            # a mostly-blank image has to match almost perfectly
                    taken.append((cx, cy, tw, th))
                    found.setdefault(i, []).append(full_box(i, (x, y, tw, th)))
                # every result screen shows gold / exp / gems. If none of those is on screen this
                # isn't a rewards screen, so a lookalike in the game world can't count as a drop
                if anchors and not any(i in anchors for i in found):
                    found = {}
                # once per result screen, say which images came close but didn't count, so a
                # tile that isn't being picked up can be traced to its image
                if found:
                    seen_screen = now
                    if diag_due == 0.0:
                        diag_due = now + 2.0            # give the tiles a moment to finish appearing
                    if not diag_done and now >= diag_due and not startup:
                        diag_done = True
                        near = sorted(((bests.get(i, 0.0), i) for i in range(len(base))
                                       if i not in found and i not in anchors
                                       and base[i] is not None
                                       and (bests.get(i, 0.0) >= 0.7 or i in why)), reverse=True)[:5]
                        if near:
                            self.log("Not counted, closest matches: " + "; ".join(
                                f"{REWARDS[i][1]} {why.get(i) or format(b, '.2f')}"
                                for b, i in near))
                    # Save new tiles (the setting in Settings > Game). The rewards appear one after
                    # another, so look again every second for a few seconds instead of once:
                    # a tile that shows up late is still caught, and tiles already saved are skipped.
                    if self.settings.get("save_unrecognised") and not startup:
                        if save_first == 0.0:
                            save_first = now
                        if 2.0 <= now - save_first <= 9.0 and now - save_last >= 1.0:
                            save_last = now
                            try:
                                self.save_unrecognised(frame, roi_box, h, found, seen_sigs)
                            except Exception as e:
                                self.log(f"Saving unrecognised tiles failed: {e}")
                elif now - seen_screen > 5:
                    diag_due, diag_done = 0.0, False
                    save_first = save_last = 0.0
                hits = []
                for i in range(len(base)):
                    boxes = sorted(found.get(i, []))
                    n = len(boxes)
                    if n:
                        last_seen[i] = now
                        if startup:                 # already on screen when you pressed Start
                            copies[i] = max(copies.get(i, 0), n)
                        elif n > copies.get(i, 0):  # new tiles of this item: count each once
                            for box in boxes[copies.get(i, 0):]:
                                hits.append((i, box))
                            copies[i] = n
                    elif (now - last_seen.get(i, 0) > REARM
                          and now - max(last_seen.get("w", 0), last_seen.get("f", 0)) > 10):
                        copies[i] = 0       # (not while this result's title is still up: flicker)
                if hits:
                    kept = []
                    for i, box in hits:          # the green EXP tile is another item: not counted
                        if REWARDS[i][1].strip().lower() == "exp" and self.is_green_tile(frame, box):
                            self.log("Ignored the green EXP tile")
                        else:
                            kept.append((i, box))
                    hits = kept
                if hits:
                    rescan_until = now + 12      # a result screen is up: make sure its title is found
                    qtys = self.read_counts(frame, [b for _, b in hits],
                                           [is_currency(REWARDS[i][1]) for i, _ in hits])
                    raws = getattr(self, "count_raw", [None] * len(qtys))
                    for (i, _), q, raw in zip(hits, qtys, raws):
                        amount = q if q else 1
                        if not q and is_currency(REWARDS[i][1]):
                            self.log(f"{REWARDS[i][1]}: couldn't read the number, counted as 1")
                        if not is_currency(REWARDS[i][1]) and amount > MAX_STACK:
                            self.log(f"{REWARDS[i][1]}: read '{raw}', which looks wrong, "
                                     f"counted as 1")
                            amount = 1
                        self.s["items"][i] += amount
                        self.log(f"{REWARDS[i][1]} x{amount}")
                        rt = raid_type_of_item(REWARDS[i][1])
                        if rt and not self.s.get("rt_locked"):
                            self.s["rt_locked"] = True
                            if self.s.get("raid_type") != rt:
                                self.s["raid_type"] = rt
                            self.log(f"{REWARDS[i][1]} only drops in {rt} raids: "
                                     f"this session counts as {rt} raids")
                        if self.alert_enabled(REWARDS[i][1]):
                            self.notify("fragment", item=REWARDS[i][1], amount=amount)

                # icons with no size of their own yet: while a result screen is up, look for them at
                # many sizes (an image cropped from the inventory can be much bigger or smaller than
                # the rest) on the rewards panel, and remember the size that matches
                on_result = now - max(last_seen.get("w", 0), last_seen.get("f", 0)) < 8
                if not startup and on_result and roi_box and learn_scans < 2 and now >= learn_next:
                    todo = [i for i in range(len(base)) if base[i] is not None
                            and not self.known_icon_scale(REWARDS[i][0], h)
                            and i not in [x for x, _ in hits]]
                    if todo:
                        learn_scans += 1
                        learn_next = now + 2.5
                        rx0, ry0, rx1, ry1 = roi_box
                        half = cv2.resize(gray[ry0:ry1, rx0:rx1], None, fx=0.5, fy=0.5,
                                          interpolation=cv2.INTER_AREA)

                        def half_score(i, a):
                            tpl = rescale(base[i], a * 0.5)
                            if (tpl is None or min(tpl.shape[:2]) < 10
                                    or half.shape[0] < tpl.shape[0] or half.shape[1] < tpl.shape[1]):
                                return 0.0
                            return float(cv2.minMaxLoc(cv2.matchTemplate(
                                half, tpl, cv2.TM_CCOEFF_NORMED))[1])

                        for i in todo:
                            if mask0[i] is None:
                                continue
                            top = (0.0, factor)
                            a = 0.3
                            while a <= 2.6:                       # coarse: 0.3x to 2.6x
                                v = half_score(i, a)
                                if v > top[0]:
                                    top = (v, a)
                                a *= 1.1
                            if top[0] >= 0.8:                     # fine: a few % either side
                                c0 = top[1]
                                for k in range(-5, 6):
                                    a = c0 * (1 + 0.015 * k)
                                    v = half_score(i, a)
                                    if v > top[0]:
                                        top = (v, a)
                            ratio = top[1] / factor
                            if top[0] >= 0.93 or (top[0] >= 0.88 and 0.7 <= ratio <= 1.4):
                                far = not (0.7 <= ratio <= 1.4)
                                self.learn_icon_scale(REWARDS[i][0], h, top[1], wide=far)
                                self.log(f"{REWARDS[i][1]} is {ratio:.2f}x the size of "
                                         f"the other icons")

                # win / fail titles: checked about every 0.75s, at a few sizes around the expected
                loop_n += 1
                # about every 0.75s, but every loop while a rewards screen is up, so a result
                # screen that is dismissed quickly can't slip past
                check_titles = (loop_n % 3 == 1) or bool(found)
                if check_titles:
                    small = cv2.resize(cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY), None, fx=0.5,
                                       fy=0.5, interpolation=cv2.INTER_AREA)
                    fedges = edge_map(small)
                    known = self.known_title_scale(h)
                    if known:
                        t_factor = known
                    elif self.det.get("title_scale"):
                        t_factor = self.det["title_scale"] * (h / (self.det.get("title_ref_h") or ref_h))
                    else:
                        t_factor = factor

                def title_best(key):
                    """Best match score for one kind of screen: (score, size adjustment, image)."""
                    best = (0.0, 1.0, 0)
                    for m in [sticky[key]] + [x for x in MULTS if x != sticky[key]]:
                        for ti, tg in enumerate(title_gray[key]):
                            v = title_score(fedges, tg, t_factor * m)
                            if v > best[0]:
                                best = (v, m, ti)
                        if best[0] >= 0.85:
                            break
                    return best

                seen = {"w": False, "f": False}
                if check_titles:
                    sw, mw, iw = title_best("w") if title_gray["w"] else (0.0, 1.0, 0)
                    sf, mf, jf = title_best("f") if title_gray["f"] else (0.0, 1.0, 0)
                    top, other = max(sw, sf), min(sw, sf)
                    if top >= TITLE_THRESH:
                        if other < TITLE_THRESH or top - other >= TITLE_MARGIN:
                            key = "w" if sw > sf else "f"
                            seen[key] = True
                            title_idx[key] = iw if key == "w" else jf
                            sticky[key] = mw if key == "w" else mf
                            if top >= 0.75:
                                self.learn_title_scale(h, t_factor * sticky[key])
                        elif now - last_ambig > 30:
                            last_ambig = now
                            self.log(f"Win ({sw:.2f}) and fail ({sf:.2f}) screens both match, "
                                     f"ignoring this one. Crop only the word that differs "
                                     f"(COMPLETED / FAILED) for win.png and fail.png.")
                    elif (known is None or now < rescan_until) and now - wide_t > 3:
                        # the title isn't where we expect (new window size, or rewards were read
                        # but no result screen matched): look at many sizes and learn the right one
                        wide_t = now
                        res = {}
                        for key in ("w", "f"):
                            best = (0.0, 1.0, 0)
                            for k in range(31):                      # coarse: 0.40x to 1.60x
                                sc = 0.4 + 0.04 * k
                                for ti, tg in enumerate(title_gray[key]):
                                    v = title_score(fedges, tg, sc)
                                    if v > best[0]:
                                        best = (v, sc, ti)
                            if best[0] > 0.3:                        # fine: around the best
                                c0 = best[1]
                                for k in range(-4, 5):
                                    sc = c0 + 0.01 * k
                                    for ti, tg in enumerate(title_gray[key]):
                                        v = title_score(fedges, tg, sc)
                                        if v > best[0]:
                                            best = (v, sc, ti)
                            res[key] = best
                        (sw, scw, iw), (sf, scf, jf) = res["w"], res["f"]
                        top, other = max(sw, sf), min(sw, sf)
                        if top >= 0.75 and (other < TITLE_THRESH or top - other >= TITLE_MARGIN):
                            key = "w" if sw > sf else "f"
                            self.learn_title_scale(h, scw if key == "w" else scf)
                            sticky[key] = 1.0
                            seen[key] = True
                            title_idx[key] = iw if key == "w" else jf
                        elif now < rescan_until:
                            self.log(f"Result screen search: win {sw:.2f} at {scw:.2f}x, "
                                     f"fail {sf:.2f} at {scf:.2f}x (needs 0.75)")
                for key in (("w", "f") if check_titles else ()):
                    if seen[key]:
                        last_seen[key] = now
                        if armed.get(key, True) and startup:
                            armed[key] = False      # a result screen left over from before Start
                            self.log("Ignoring the result screen already showing at start")
                        elif armed.get(key, True):
                            armed[key] = False
                            learn_scans = 0
                            if self.since_result > 5:
                                self.gaps.append(self.since_result)
                            self.since_result, self.stuck_sent = 0.0, False
                            paths = title_paths[key]
                            kind = result_kind(paths[title_idx[key]]) if paths else None
                            kind = kind or last_kind     # a plain "FAILED" image: same as the last result
                            if kind:
                                last_kind = kind
                            label = {"raid": "Raid", "mission": "Mission"}.get(kind, "Run")
                            if key == "w":
                                self.s["won"] += 1
                                if kind:
                                    self.s["kinds"][kind]["won"] += 1
                                if self.raid_time >= MIN_CLEAR:
                                    self.s["clears"].append(round(self.raid_time, 1))
                                self.log(f"{label} completed in {self.raid_time:.0f}s")
                            else:
                                self.s["lost"] += 1
                                if kind:
                                    self.s["kinds"][kind]["lost"] += 1
                                self.log(f"{label} lost")
                    elif now - last_seen.get(key, 0) > TITLE_REARM:
                        armed[key] = True       # gone long enough: the next one is a new result
                if check_titles:
                    startup = False
                time.sleep(0.25)

    # ================= refresh =================
    def put(self, widget, **kw):
        """configure() only when something actually changed (each configure redraws the widget)."""
        key = id(widget)
        val = tuple(sorted(kw.items()))
        if self.ui_cache.get(key) == val:
            return
        self.ui_cache[key] = val
        widget.configure(**kw)

    def update_banner(self):
        """Big always-on-top countdown and recording timer, readable over the game."""
        kind = text = sub = None
        if self.start_pending and self.countdown_end:
            left = self.countdown_end - time.time()
            if left > 0:
                kind, text = "count", str(int(left) + 1 if left % 1 else int(left))
                sub = f"Starting... press {self.hk('stop')} to cancel"
        elif self.record_pending and self.rec_countdown_end:
            left = self.rec_countdown_end - time.time()
            if left > 0:
                kind, text = "count", str(int(left) + 1 if left % 1 else int(left))
                sub = f"Recording starts... press {self.hk('record')} to cancel"
        elif self.recording:
            secs = int(time.time() - self.rec_t0)
            kind, text = "rec", f"REC  {secs // 60}:{secs % 60:02d}"
            sub = f"Recording your macro. Press {self.hk('record')} to stop"
        if kind is None:
            if self.banner:
                try:
                    self.banner.destroy()
                except Exception:
                    pass
                self.banner, self.banner_kind = None, None
            return
        try:
            if self.banner is None or self.banner_kind != kind:
                if self.banner:
                    self.banner.destroy()
                color = ACCENT_HI if kind == "count" else RED
                b = ctk.CTkToplevel(self)
                b.withdraw()
                b.overrideredirect(True)
                b.attributes("-topmost", True)
                b.attributes("-alpha", 0.93)
                b.configure(fg_color=PANEL)
                box = ctk.CTkFrame(b, fg_color=PANEL, corner_radius=0, border_width=3,
                                   border_color=color)
                box.pack(fill="both", expand=True)
                self.banner_label = ctk.CTkLabel(
                    box, text="", font=(FONT, 72 if kind == "count" else 44, "bold"),
                    text_color=color)
                self.banner_label.pack(padx=44 if kind == "count" else 34,
                                       pady=(10, 0) if kind == "count" else (10, 0))
                self.banner_sub = ctk.CTkLabel(box, text="", font=(FONT, 13), text_color=MUTED)
                self.banner_sub.pack(padx=20, pady=(0, 12))
                self.banner_label.configure(text=text)
                b.update_idletasks()
                l, t, w, h, _ = game_rect()
                bw, bh = b.winfo_reqwidth(), b.winfo_reqheight()
                x = l + (w - bw) // 2
                y = t + 28
                b.geometry(f"+{max(0, x)}+{max(0, y)}")
                b.deiconify()
                self.banner, self.banner_kind = b, kind
            self.banner_label.configure(text=text)
            self.banner_sub.configure(text=sub)
        except Exception as e:
            self.banner, self.banner_kind = None, None
            self.log(f"Could not show the countdown: {e}")

    def update_ui(self):
        s = self.s
        self.refresh_mask_rects()
        self.update_banner()
        games = s["won"] + s["lost"]
        pct = s["won"] / games if games else 0
        if self.overlay:
            self.update_overlay()
        page = None if self.overlay else self.page      # main window is hidden in overlay mode

        if page == "dash":
            if self.recording:
                look = ("Recording", "#3b1d2a", RED)
            else:
                look = {"running": ("Running", "#10331f", GREEN),
                        "paused": ("Paused", "#3a3210", YELLOW),
                        "idle": ("Idle", PANEL2, MUTED)}[self.state_name]
            self.put(self.chip, text=look[0], fg_color=look[1], text_color=look[2])
            self.put(self.step_label, text=self.step_title)
            self.put(self.step_sub, text=self.step_detail)
            self.put(self.step_count, text=self.step_count_text)
            prog = round(self.progress_val, 3)
            if prog != self.last_prog:
                self.last_prog = prog
                self.progress.set(prog)

            if pct != self.ring_sig:
                self.ring_sig = pct
                self.draw_ring(pct)
            self.put(self.won_lost, text=f"{s['won']} won / {s['lost']} lost")
            self.put(self.runs_big, text=str(s["runs"]))
            hrs = s["seconds"] / 3600
            self.put(self.rate_label,
                     text=f"{s['won'] / hrs:.1f} per hour" if hrs > 0.01 else "0.0 per hour")
            self.put(self.time_big, text=hms(s["seconds"]))
            self.put(self.raid_label, text=f"Current run {int(self.raid_time) // 60}:"
                                           f"{int(self.raid_time) % 60:02d}")
            for i, lab in self.reward_labels:
                v = s["items"][i]
                self.put(lab, text=f"{v:,}", text_color=TEXT if v else MUTED)
            ids = tuple(i for i in self.tile_ids if s["items"][i] > 0)
            if ids != self.tile_sig:
                self.tile_sig = ids
                self.layout_cells(self.tile_cells, ids, 4, 3, self.tile_hint)
            for i, lab in self.currency_labels:
                self.put(lab, text=short_num(s["items"][i]))
            self.put(self.median_label,
                     text=f"median {statistics.median(s['clears'][-40:]):.0f}s"
                     if s["clears"] else "")
            self.draw_chart()

        if page == "macro":
            l, t, w, h, found = game_rect()
            self.put(self.window_info,
                     text=(f"Roblox window found: {w} x {h}" if found
                           else f"Roblox window not found, using the full screen ({w} x {h})"))
            if self.macro:
                self.put(self.macro_info,
                         text=f"Active macro: {self.macro_name}, {len(self.macro['events'])} "
                              f"events, {self.macro['duration']:.1f}s, recorded at "
                              f"{self.macro['ref_w']} x {self.macro['ref_h']}")
            else:
                self.put(self.macro_info,
                         text="No macro yet. Record one or import one to start.")
            self.put(self.rec_status,
                     text=f"Recording... {len(self.rec_events)} events" if self.recording else "")
            if self.test_text != self.test_shown:
                self.test_shown = self.test_text
                if self.test_text:
                    self.test_box.configure(state="normal")
                    self.test_box.delete("1.0", "end")
                    self.test_box.insert("end", self.test_text)
                    self.test_box.configure(state="disabled")
                    if not self.test_box.winfo_ismapped():
                        self.test_box.pack(fill="x", pady=(8, 0))
                else:
                    self.test_box.pack_forget()

    def refresh(self):
        now = time.time()
        dt = now - self.last_tick
        self.last_tick = now
        if self.state_name == "running":
            self.s["seconds"] += dt
            self.raid_time += dt
            self.since_result += dt
            iv = self.summary_minutes() * 60
            hours_done = int(self.s["seconds"] // iv)
            if hours_done > self.hourly_sent:
                self.hourly_sent = hours_done
                if self.settings.get("discord", {}).get("hourly_summary", False) and self.s["runs"]:
                    self.send_summary(hourly=True)
            if (not self.stuck_sent and len(self.gaps) >= 3
                    and self.since_result > STUCK_FACTOR * statistics.median(self.gaps[-20:])):
                self.stuck_sent = True
                mins = self.since_result / 60
                self.log(f"No result for {mins:.0f} min, macro may be stuck")
                self.play("alert")
                self.notify("stuck", minutes=round(mins),
                            usual=round(statistics.median(self.gaps[-20:]) / 60, 1))

        try:
            self.win_rect = (self.winfo_rootx(), self.winfo_rooty(),
                             self.winfo_width(), self.winfo_height())
        except Exception:
            pass

        self.update_ui()

        try:
            while True:
                line = self.log_q.get_nowait()
                self.log_box.configure(state="normal")
                self.log_box.insert("end", line + "\n")
                self.log_box.see("end")
                self.log_box.configure(state="disabled")
        except Empty:
            pass

        busy = (self.state_name != "idle" or self.recording or self.start_pending
                or self.record_pending)
        self.after(250 if busy else 500, self.refresh)


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin():
    """Start this program again with the Windows admin prompt. True if it was started
    (the caller should then exit), False if the prompt was declined or failed."""
    try:
        if getattr(sys, "frozen", False):
            exe, params = sys.executable, "--elevated"
        else:
            exe = sys.executable
            params = f'"{os.path.abspath(__file__)}" --elevated'
        r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, os.getcwd(), 1)
        return int(r) > 32
    except Exception:
        return False


if __name__ == "__main__":
    # "Run as administrator on start" (Settings > App). Needed only when the game itself runs as
    # admin, because Windows blocks a normal program from sending keys into an admin window.
    try:
        with open(SETTINGS_FILE) as f:
            _want_admin = bool(json.load(f).get("run_as_admin", False))
    except Exception:
        _want_admin = False
    if _want_admin and not is_admin() and "--elevated" not in sys.argv:
        if relaunch_as_admin():
            sys.exit(0)
    ctk.set_appearance_mode("dark")
    App().mainloop()
