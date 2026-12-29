import ctypes
from ctypes import wintypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import winreg
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageDraw
import pystray

from ocr_tool import ScreenSnipper, recognize_pil_image

# Per-monitor DPI awareness so multi-monitor snipping aligns 1:1
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

APP_NAME = "MouseHub"
APP_VERSION = "2.1.0"
IS_FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
ICON_PATH = APP_DIR / "mousehub.ico"

# Color themes (instant live switching)
THEMES: dict[str, dict[str, str]] = {
    "violet": {
        "name": "🟣 Фиолетовая",
        "bg": "#110f1a",
        "panel": "#181526",
        "card": "#1f1b30",
        "card_active": "#282140",
        "card_alt": "#2b2542",
        "border": "#332c4f",
        "accent": "#8b5cf6",
        "accent_hover": "#7c3aed",
        "accent_soft": "#a78bfa",
        "text": "#f3f0ff",
        "muted": "#a39bc2",
        "btn_fg": "#ffffff",
        "green": "#34d399",
        "amber": "#fbbf24",
        "blue": "#60a5fa",
        "red": "#f87171",
    },
    "obsidian": {
        "name": "🌑 Обсидиан",
        "bg": "#0e1116",
        "panel": "#151a22",
        "card": "#1c222d",
        "card_active": "#232c3b",
        "card_alt": "#273040",
        "border": "#303a4d",
        "accent": "#3b82f6",
        "accent_hover": "#2563eb",
        "accent_soft": "#60a5fa",
        "text": "#f1f5f9",
        "muted": "#94a3b8",
        "btn_fg": "#ffffff",
        "green": "#34d399",
        "amber": "#fbbf24",
        "blue": "#60a5fa",
        "red": "#f87171",
    },
    "cyber": {
        "name": "🌊 Кибер-циан",
        "bg": "#09101a",
        "panel": "#0f1928",
        "card": "#152336",
        "card_active": "#192d46",
        "card_alt": "#1e324d",
        "border": "#264060",
        "accent": "#06b6d4",
        "accent_hover": "#0891b2",
        "accent_soft": "#22d3ee",
        "text": "#ecfeff",
        "muted": "#8ab4c9",
        "btn_fg": "#07131d",
        "green": "#34d399",
        "amber": "#fbbf24",
        "blue": "#38bdf8",
        "red": "#fb7185",
    },
    "emerald": {
        "name": "🌿 Изумруд",
        "bg": "#0c1411",
        "panel": "#121e19",
        "card": "#182822",
        "card_active": "#1e352c",
        "card_alt": "#243d33",
        "border": "#2d4c40",
        "accent": "#10b981",
        "accent_hover": "#059669",
        "accent_soft": "#34d399",
        "text": "#ecfdf5",
        "muted": "#8fb8a8",
        "btn_fg": "#051912",
        "green": "#34d399",
        "amber": "#fbbf24",
        "blue": "#60a5fa",
        "red": "#f87171",
    },
    "light": {
        "name": "☀️ Светлая",
        "bg": "#f2f4f8",
        "panel": "#ffffff",
        "card": "#f8f9fc",
        "card_active": "#ede9fe",
        "card_alt": "#e5e7f0",
        "border": "#d5d9e5",
        "accent": "#7c3aed",
        "accent_hover": "#6d28d9",
        "accent_soft": "#6d28d9",
        "text": "#18181b",
        "muted": "#64748b",
        "btn_fg": "#ffffff",
        "green": "#059669",
        "amber": "#d97706",
        "blue": "#2563eb",
        "red": "#dc2626",
    },
}

THEME_ORDER = ["violet", "obsidian", "cyber", "emerald", "light"]
THEME_NAMES = [THEMES[k]["name"] for k in THEME_ORDER]
THEME_NAME_TO_ID = {THEMES[k]["name"]: k for k in THEME_ORDER}

_MUTEX_HANDLE = None


def ensure_single_instance() -> bool:
    global _MUTEX_HANDLE
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _MUTEX_HANDLE = k32.CreateMutexW(None, False, f"Local\\{APP_NAME}_SingleInstance_Mutex")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False
    return True


# Complete Virtual Key map (F1..F24, modifiers, navigation, media, letters, digits, numpad)
VK_MAP: dict[str, int] = {}
for _i in range(1, 25):
    VK_MAP[f"F{_i}"] = 0x70 + (_i - 1)
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    VK_MAP[_c] = ord(_c)
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)
for _n in range(10):
    VK_MAP[f"Num{_n}"] = 0x60 + _n

VK_MAP.update({
    "Ctrl": 0xA2,
    "LCtrl": 0xA2,
    "RCtrl": 0xA3,
    "Shift": 0xA0,
    "LShift": 0xA0,
    "RShift": 0xA1,
    "Alt": 0xA4,
    "LAlt": 0xA4,
    "RAlt": 0xA5,
    "Win": 0x5B,
    "LWin": 0x5B,
    "RWin": 0x5C,
    "Tab": 0x09,
    "Enter": 0x0D,
    "Esc": 0x1B,
    "Space": 0x20,
    "Backspace": 0x08,
    "Delete": 0x2E,
    "Insert": 0x2D,
    "Home": 0x24,
    "End": 0x23,
    "PgUp": 0x21,
    "PgDn": 0x22,
    "Left": 0x25,
    "Up": 0x26,
    "Right": 0x27,
    "Down": 0x28,
    "Pause": 0x13,
    "ScrollLock": 0x91,
    "PrintScreen": 0x2C,
    "Num*": 0x6A,
    "Num+": 0x6B,
    "Num-": 0x6D,
    "Num.": 0x6E,
    "Num/": 0x6F,
    "VolumeMute": 0xAD,
    "VolumeDown": 0xAE,
    "VolumeUp": 0xAF,
    "MediaNext": 0xB0,
    "MediaPrev": 0xB1,
    "MediaStop": 0xB2,
    "MediaPlayPause": 0xB3,
})

VK_MAP_LOWER = {k.lower(): v for k, v in VK_MAP.items()}
VK_ALIASES = {
    "control": 0xA2,
    "lcontrol": 0xA2,
    "rcontrol": 0xA3,
    "del": 0x2E,
    "ins": 0x2D,
    "bs": 0x08,
    "back": 0x08,
    "ret": 0x0D,
    "return": 0x0D,
    "escape": 0x1B,
    "pgup": 0x21,
    "pageup": 0x21,
    "pgdn": 0x22,
    "pagedown": 0x22,
    "super": 0x5B,
    "meta": 0x5B,
    "prtsc": 0x2C,
    "→": 0x27,
    "->": 0x27,
    "←": 0x25,
    "<-": 0x25,
    "↑": 0x26,
    "↓": 0x28,
    "[": 0xDB,
    "]": 0xDD,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "-": 0xBD,
    "=": 0xBB,
}

MODIFIER_VKS = {0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C}

VK_TO_NAME: dict[int, str] = {}
for _name, _vk in VK_MAP.items():
    if _vk not in VK_TO_NAME:
        VK_TO_NAME[_vk] = _name
VK_TO_NAME.setdefault(0x11, "Ctrl")
VK_TO_NAME.setdefault(0x10, "Shift")
VK_TO_NAME.setdefault(0x12, "Alt")

TRIGGER_KEY_CHOICES = (
    [f"F{i}" for i in range(13, 25)]
    + [f"F{i}" for i in range(1, 13)]
    + ["Pause", "ScrollLock", "Insert", "Home", "End", "PgUp", "PgDn"]
    + [f"Num{i}" for i in range(10)]
    + ["Num/", "Num*", "Num-", "Num+"]
)

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24,
    0x25, 0x26, 0x27, 0x28,
    0x2C, 0x2D, 0x2E,
    0x5B, 0x5C,
    0xA3, 0xA5,
    0x6F,
}

# Action types available in the "+ Добавить бинд" constructor
ACTION_TYPES = [
    ("shortcut", "⌨️ Комбинация клавиш (Win + Ctrl + →, Ctrl + B и др.)"),
    ("desktop_cycle", "🔄 Перелистнуть рабочий стол по кругу (Win + Ctrl + → / ←)"),
    ("ocr", "🔍 OCR-скриншот текста → буфер обмена"),
    ("topmost", "📌 Закрепить / открепить окно поверх всех"),
    ("fix_taskbar", "🛠️ Починить автоскрытие панели задач"),
    ("media_play_pause", "⏯️ Медиа: Пауза / Плей"),
    ("media_next", "⏭️ Медиа: Следующий трек"),
    ("media_prev", "⏮️ Медиа: Предыдущий трек"),
    ("volume_mute", "🔇 Звук: Вкл / Выкл (Mute)"),
    ("launch", "🚀 Запустить программу (.exe / .bat)"),
]
ACTION_TYPE_BY_ID = {a[0]: a[1] for a in ACTION_TYPES}
ACTION_TYPE_TITLES = [a[1] for a in ACTION_TYPES]
ACTION_TITLE_TO_ID = {a[1]: a[0] for a in ACTION_TYPES}

# Quick-insert shortcut templates (always shows real key combination!)
QUICK_SHORTCUTS = [
    ("Win + Ctrl + →  (Следующий рабочий стол)", "Win + Ctrl + Right"),
    ("Win + Ctrl + ←  (Предыдущий рабочий стол)", "Win + Ctrl + Left"),
    ("Win + Tab  (Обзор рабочих столов)", "Win + Tab"),
    ("Win + D  (Свернуть / вернуть все окна)", "Win + D"),
    ("Win + Shift + S  (Скриншот Windows)", "Win + Shift + S"),
    ("Ctrl + B  (Разрезать клип в DaVinci)", "Ctrl + B"),
    ("Shift + Backspace  (Удалить со сдвигом)", "Shift + Backspace"),
    ("Ctrl + Z  (Отменить)", "Ctrl + Z"),
    ("Ctrl + Shift + Z  (Повторить)", "Ctrl + Shift + Z"),
    ("Alt + Tab  (Переключить окно)", "Alt + Tab"),
    ("Ctrl + W  (Закрыть вкладку)", "Ctrl + W"),
    ("Alt + F4  (Закрыть окно)", "Alt + F4"),
]

PROFILE_ICONS = ["⚡", "🎮", "🎬", "🖥️", "🎧", "💻", "🎨", "🌐", "🛠️", "🚀", "📁", "⭐"]

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# Explicit 64-bit Win32 signatures
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
user32.SetWindowLongW.restype = wintypes.LONG
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", INPUT_UNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


def resolve_vk(token: str) -> int | None:
    t = token.strip()
    if not t:
        return None
    if t in VK_MAP:
        return VK_MAP[t]
    low = t.lower()
    if low in VK_MAP_LOWER:
        return VK_MAP_LOWER[low]
    if low in VK_ALIASES:
        return VK_ALIASES[low]
    return None


def parse_combo(combo_str: str) -> list[int]:
    # Support "Win + Ctrl + ->", "Win + Ctrl + Right", "Ctrl+B", etc.
    raw = combo_str.replace("->", " Right ").replace("<-", " Left ")
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    vks = []
    for p in parts:
        vk = resolve_vk(p)
        if vk is not None:
            vks.append(vk)
    return vks


def format_combo_pretty(combo_str: str) -> str:
    raw = combo_str.replace("->", "Right").replace("<-", "Left")
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    pretty = []
    arrow_map = {"right": "→", "left": "←", "up": "↑", "down": "↓"}
    for p in parts:
        low = p.lower()
        if low in arrow_map:
            pretty.append(arrow_map[low])
        elif low in ("ctrl", "control", "lctrl", "rctrl"):
            pretty.append("Ctrl")
        elif low in ("shift", "lshift", "rshift"):
            pretty.append("Shift")
        elif low in ("alt", "lalt", "ralt"):
            pretty.append("Alt")
        elif low in ("win", "lwin", "rwin", "super", "meta"):
            pretty.append("Win")
        elif len(p) == 1:
            pretty.append(p.upper())
        else:
            pretty.append(p[0].upper() + p[1:])
    return " + ".join(pretty) if pretty else combo_str


def send_vks(vks: list[int], pre_delay: float = 0.02):
    if not vks:
        return
    if pre_delay > 0:
        time.sleep(pre_delay)
    events = []
    for vk in vks:
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.u.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
        events.append(inp)
    for vk in reversed(vks):
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.u.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
        events.append(inp)
    arr = (INPUT * len(events))(*events)
    user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def send_combo(combo_name: str):
    vks = parse_combo(combo_name)
    if vks:
        send_vks(vks)


def get_virtual_desktop_info() -> tuple[int | None, int]:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops",
            0,
            winreg.KEY_READ,
        ) as k:
            ids_blob, _ = winreg.QueryValueEx(k, "VirtualDesktopIDs")
            total = len(ids_blob) // 16
            if total <= 0:
                return None, 0
            try:
                cur_blob, _ = winreg.QueryValueEx(k, "CurrentVirtualDesktop")
            except FileNotFoundError:
                cur_blob = None
            if cur_blob and len(cur_blob) == 16:
                for idx in range(total):
                    if ids_blob[idx * 16 : (idx + 1) * 16] == cur_blob:
                        return idx, total
            return None, total
    except Exception:
        return None, 0


def switch_virtual_desktop_cycle() -> tuple[str, str]:
    cur_idx, total = get_virtual_desktop_info()
    vk_ctrl, vk_win, vk_left, vk_right = VK_MAP["Ctrl"], VK_MAP["Win"], VK_MAP["Left"], VK_MAP["Right"]

    if total == 1:
        return "🖥️ Только 1 рабочий стол", "Нажми Win + Ctrl + D, чтобы создать второй"

    if cur_idx is not None and total >= 2:
        if cur_idx < total - 1:
            send_vks([vk_ctrl, vk_win, vk_right])
            return f"🖥️ Рабочий стол {cur_idx + 2} / {total}", "Win + Ctrl + →"
        else:
            for i in range(cur_idx):
                send_vks([vk_ctrl, vk_win, vk_left], pre_delay=0.02 if i == 0 else 0.05)
            return f"🖥️ Рабочий стол 1 / {total}", "Win + Ctrl + ←"
    send_vks([vk_ctrl, vk_win, vk_right])
    return "🖥️ Рабочий стол", "Win + Ctrl + →"


def fix_windows_taskbar() -> tuple[str, str]:
    HWND_TOPMOST = wintypes.HWND(-1)
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    fixed = 0
    for cls in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        hwnd = user32.FindWindowW(cls, None)
        if hwnd:
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            fixed += 1
    if fixed:
        return "🛠️ Панель задач возвращена поверх окон", f"Обновлено панелей: {fixed}"
    return "⚠ Панель задач не найдена", ""


def toggle_active_window_topmost() -> tuple[str, str]:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "error", "Нет активного окна"
    root_hwnd = user32.GetAncestor(hwnd, 2)
    if root_hwnd:
        hwnd = root_hwnd

    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value.strip() or "Окно"
    if title in ("Program Manager", "Windows Shell Experience Host", ""):
        return "error", "Нельзя закрепить рабочий стол"

    GWL_EXSTYLE = -20
    WS_EX_TOPMOST = 0x00000008
    HWND_TOPMOST = wintypes.HWND(-1)
    HWND_NOTOPMOST = wintypes.HWND(-2)
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010

    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    was_top = bool(style & WS_EX_TOPMOST)
    target = HWND_NOTOPMOST if was_top else HWND_TOPMOST
    ok = user32.SetWindowPos(hwnd, target, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    now_top = bool(user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)
    short_title = title[:38] + ("…" if len(title) > 38 else "")

    if not ok or now_top == was_top:
        return "denied", f"Окно защищено правами админа: {short_title}"
    return ("pinned" if now_top else "unpinned"), short_title


def copy_to_clipboard(text: str):
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]

    data = (text + "\0").encode("utf-16-le")
    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    ptr = kernel32.GlobalLock(hmem)
    ctypes.memmove(ptr, data, len(data))
    kernel32.GlobalUnlock(hmem)
    if user32.OpenClipboard(0):
        user32.EmptyClipboard()
        user32.SetClipboardData(CF_UNICODETEXT, hmem)
        user32.CloseClipboard()


def describe_bind(bind: dict) -> tuple[str, str]:
    """Return (command_display, optional_note) for a bind entry."""
    act = bind.get("action", "shortcut")
    val = bind.get("value", "")
    note = bind.get("note", "").strip()
    if act == "shortcut":
        return format_combo_pretty(val) or "—", note
    if act == "desktop_cycle":
        return "Win + Ctrl + → / ← (по кругу)", note or "Перелистывание рабочего стола"
    if act == "launch":
        cmd = Path(val).name if val else "Программа"
        return f"🚀 {cmd}", note or val
    labels = {
        "ocr": ("🔍 OCR-скриншот → буфер", ""),
        "topmost": ("📌 Закрепить окно поверх всех", ""),
        "fix_taskbar": ("🛠️ Починить панель задач", ""),
        "media_play_pause": ("⏯️ MediaPlayPause", "Пауза / Плей"),
        "media_next": ("⏭️ MediaNext", "Следующий трек"),
        "media_prev": ("⏮️ MediaPrev", "Предыдущий трек"),
        "volume_mute": ("🔇 VolumeMute", "Вкл / Выкл звук"),
    }
    main, sub = labels.get(act, (act, ""))
    return main, note or sub


def default_config() -> dict:
    """Clean, empty starter profile so every user builds their own binds freely."""
    return {
        "switch_key": "F16",
        "theme": "violet",
        "active_profile_index": 0,
        "profiles": [
            {
                "id": "profile_1",
                "name": "Профиль 1",
                "icon": "⚡",
                "passthrough": False,
                "bindings": [],
            }
        ],
    }


def normalize_config(cfg: dict) -> dict:
    if not isinstance(cfg.get("profiles"), list) or not cfg["profiles"]:
        return default_config()
    if "switch_key" not in cfg or not resolve_vk(str(cfg["switch_key"])):
        cfg["switch_key"] = "F16"
    if cfg.get("theme") not in THEMES:
        cfg["theme"] = "violet"

    # Migrate legacy dict-based bindings -> ordered list of {key, action, value, note}
    for idx, p in enumerate(cfg["profiles"]):
        p.setdefault("id", f"profile_{idx + 1}")
        p.setdefault("name", f"Профиль {idx + 1}")
        p.setdefault("icon", "⚡")
        p.setdefault("passthrough", False)
        raw_b = p.get("bindings", [])
        if isinstance(raw_b, dict):
            migrated = []
            for k, entry in raw_b.items():
                if not isinstance(entry, dict):
                    continue
                act = entry.get("action", "none")
                if act == "none":
                    continue
                val = entry.get("value", "")
                if act == "desktop_next":
                    act, val = "shortcut", "Win + Ctrl + Right"
                elif act == "desktop_prev":
                    act, val = "shortcut", "Win + Ctrl + Left"
                elif act == "task_view":
                    act, val = "shortcut", "Win + Tab"
                elif act == "minimize_all":
                    act, val = "shortcut", "Win + D"
                migrated.append({
                    "key": k,
                    "action": act,
                    "value": val,
                    "note": entry.get("note", ""),
                })
            p["bindings"] = migrated
        elif not isinstance(raw_b, list):
            p["bindings"] = []

    cfg["active_profile_index"] = int(cfg.get("active_profile_index", 0)) % len(cfg["profiles"])
    return cfg


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            if "profiles" in d:
                d = normalize_config(d)
                save_config(d)
                return d
        except Exception:
            pass
    cfg = default_config()
    save_config(cfg)
    return cfg


def save_config(cfg: dict):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def is_startup_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except Exception:
        return False


def set_startup_enabled(enable: bool):
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
        if enable:
            if IS_FROZEN:
                cmd = f'"{Path(sys.executable).resolve()}" --minimized'
            else:
                vbs = APP_DIR / "MouseHub.vbs"
                cmd = f'wscript.exe "{vbs}" --minimized'
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


def create_tray_icon() -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 60, 60], radius=14, fill=(139, 92, 246, 255))
    d.rounded_rectangle([18, 12, 46, 52], radius=14, fill=(243, 240, 255, 255))
    d.line([(32, 12), (32, 29)], fill=(124, 58, 237, 255), width=3)
    d.rounded_rectangle([29, 18, 35, 27], radius=2, fill=(124, 58, 237, 255))
    if not ICON_PATH.exists():
        try:
            img.save(ICON_PATH, format="ICO", sizes=[(64, 64), (32, 32), (16, 16)])
        except Exception:
            pass
    return img


# Low-level keyboard hook (WH_KEYBOARD_LL)
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
LLKHF_INJECTED = 0x00000010


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_longlong
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]


def is_vk_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


class FloatingHUD:
    """Click-through, non-activating HUD pill shown briefly on primary monitor."""

    def __init__(self, root: tk.Tk, theme: dict[str, str]):
        self.root = root
        self.theme = theme
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.94)
        self.win.configure(bg=theme["accent"])

        self.inner = tk.Frame(self.win, bg=theme["panel"], padx=20, pady=10)
        self.inner.pack(padx=2, pady=2)

        self.lbl_title = tk.Label(self.inner, text="", bg=theme["panel"], fg=theme["text"], font=("Segoe UI", 13, "bold"))
        self.lbl_title.pack()
        self.lbl_sub = tk.Label(self.inner, text="", bg=theme["panel"], fg=theme["muted"], font=("Segoe UI", 9))
        self.lbl_sub.pack(pady=(2, 0))

        self.win.update_idletasks()
        try:
            hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOOLWINDOW = 0x00000080
            st = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, st | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        except Exception:
            pass

        self.win.withdraw()
        self._hide_job = None

    def apply_theme(self, theme: dict[str, str]):
        self.theme = theme
        self.inner.configure(bg=theme["panel"])
        self.lbl_title.configure(bg=theme["panel"], fg=theme["text"])
        self.lbl_sub.configure(bg=theme["panel"], fg=theme["muted"])

    def show(self, title: str, subtitle: str = "", border_color: str | None = None, duration_ms: int = 2000):
        col = border_color or self.theme["accent"]

        def _do():
            if self._hide_job:
                self.root.after_cancel(self._hide_job)
            self.win.configure(bg=col)
            self.lbl_title.config(text=title)
            self.lbl_sub.config(text=subtitle)
            self.win.update_idletasks()
            w = self.win.winfo_reqwidth()
            sw = self.root.winfo_screenwidth()
            x = max(20, (sw - w) // 2)
            self.win.geometry(f"+{x}+36")
            self.win.deiconify()
            try:
                hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
                user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
            except Exception:
                pass
            self._hide_job = self.root.after(duration_ms, self.win.withdraw)

        self.root.after(0, _do)


class BindEditorDialog(tk.Toplevel):
    """Add or edit a single bind: pick trigger key + choose command / hotkey combo."""

    def __init__(self, app: "MouseHubApp", profile_idx: int, bind_idx: int | None = None):
        super().__init__(app.root)
        self.app = app
        self.t = app.theme()
        self.profile_idx = profile_idx
        self.bind_idx = bind_idx
        self.is_new = bind_idx is None

        prof = app.cfg["profiles"][profile_idx]
        if self.is_new:
            used_keys = {b.get("key") for b in prof.get("bindings", [])} | {app.cfg.get("switch_key", "F16")}
            default_key = next((k for k in TRIGGER_KEY_CHOICES if k not in used_keys), "F13")
            self.bind = {"key": default_key, "action": "shortcut", "value": "Win + Ctrl + Right", "note": ""}
        else:
            self.bind = json.loads(json.dumps(prof["bindings"][bind_idx]))

        self.title("Новый бинд" if self.is_new else f"Редактировать бинд ({self.bind['key']})")
        self.configure(bg=self.t["bg"])
        self.geometry("620x470")
        self.minsize(580, 440)
        self.transient(app.root)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Header
        hdr = tk.Frame(self, bg=self.t["panel"], padx=16, pady=12)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text="➕ Добавить бинд" if self.is_new else "✏️ Изменить бинд",
            bg=self.t["panel"], fg=self.t["text"], font=("Segoe UI", 12, "bold"),
        ).pack(side="left")

        body = tk.Frame(self, bg=self.t["bg"], padx=16, pady=14)
        body.pack(fill="both", expand=True)

        # Step 1: Trigger key
        step1 = tk.Frame(body, bg=self.t["card"], padx=14, pady=12)
        step1.pack(fill="x", pady=(0, 12))
        tk.Label(step1, text="1. Клавиша-триггер (кнопка мыши / клавиатуры):", bg=self.t["card"], fg=self.t["text"], font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))
        r1 = tk.Frame(step1, bg=self.t["card"])
        r1.pack(fill="x")
        self.var_key = tk.StringVar(value=self.bind.get("key", "F13"))
        ttk.Combobox(r1, textvariable=self.var_key, values=TRIGGER_KEY_CHOICES, width=14, state="readonly").pack(side="left")
        self.btn_cap_trigger = tk.Button(
            r1, text="🎯 Поймать клавишу", bg=self.t["card_alt"], fg=self.t["text"],
            activebackground=self.t["accent"], activeforeground=self.t["btn_fg"],
            relief="flat", padx=12, pady=4, font=("Segoe UI", 9, "bold"), command=self._capture_trigger,
        )
        self.btn_cap_trigger.pack(side="left", padx=10)

        # Step 2: Action / Command
        step2 = tk.Frame(body, bg=self.t["card"], padx=14, pady=12)
        step2.pack(fill="both", expand=True)
        tk.Label(step2, text="2. Команда, которую она выполняет:", bg=self.t["card"], fg=self.t["text"], font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 8))

        cur_act = self.bind.get("action", "shortcut")
        if cur_act not in ACTION_TYPE_BY_ID:
            cur_act = "shortcut"
        self.var_action = tk.StringVar(value=ACTION_TYPE_BY_ID[cur_act])
        cb_act = ttk.Combobox(step2, textvariable=self.var_action, values=ACTION_TYPE_TITLES, state="readonly")
        cb_act.pack(fill="x", pady=(0, 10))
        cb_act.bind("<<ComboboxSelected>>", self._on_action_change)

        # Dynamic panel for shortcut OR launch
        self.param_frame = tk.Frame(step2, bg=self.t["card"])
        self.param_frame.pack(fill="x")

        # Shortcut widgets
        self.shortcut_box = tk.Frame(self.param_frame, bg=self.t["card"])
        tk.Label(self.shortcut_box, text="Комбинация клавиш (например: Win + Ctrl + Right, Win + Alt + Right, Ctrl + B):", bg=self.t["card"], fg=self.t["muted"], font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 4))
        sr1 = tk.Frame(self.shortcut_box, bg=self.t["card"])
        sr1.pack(fill="x", pady=(0, 8))
        self.var_combo = tk.StringVar(value=self.bind.get("value", "") if cur_act == "shortcut" else "Win + Ctrl + Right")
        tk.Entry(
            sr1, textvariable=self.var_combo, bg=self.t["bg"], fg=self.t["text"],
            insertbackground=self.t["text"], relief="flat", font=("Consolas", 10, "bold"),
        ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self.btn_rec_combo = tk.Button(
            sr1, text="🎙️ Записать хоткей", bg=self.t["accent"], fg=self.t["btn_fg"],
            activebackground=self.t["accent_hover"], relief="flat", padx=12, pady=5,
            font=("Segoe UI", 9, "bold"), command=self._capture_combo,
        )
        self.btn_rec_combo.pack(side="right")

        sr2 = tk.Frame(self.shortcut_box, bg=self.t["card"])
        sr2.pack(fill="x")
        tk.Label(sr2, text="Быстрый выбор:", bg=self.t["card"], fg=self.t["muted"], font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))
        self.var_quick = tk.StringVar(value="— Выбрать готовую комбинацию —")
        cb_q = ttk.Combobox(sr2, textvariable=self.var_quick, values=[q[0] for q in QUICK_SHORTCUTS], state="readonly")
        cb_q.pack(side="left", fill="x", expand=True)
        cb_q.bind("<<ComboboxSelected>>", self._apply_quick_shortcut)

        # Launch widgets
        self.launch_box = tk.Frame(self.param_frame, bg=self.t["card"])
        tk.Label(self.launch_box, text="Путь к программе (.exe / .bat):", bg=self.t["card"], fg=self.t["muted"], font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 4))
        lr1 = tk.Frame(self.launch_box, bg=self.t["card"])
        lr1.pack(fill="x")
        self.var_path = tk.StringVar(value=self.bind.get("value", "") if cur_act == "launch" else "")
        tk.Entry(
            lr1, textvariable=self.var_path, bg=self.t["bg"], fg=self.t["text"],
            insertbackground=self.t["text"], relief="flat", font=("Consolas", 9),
        ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        tk.Button(
            lr1, text="Обзор...", bg=self.t["card_alt"], fg=self.t["text"],
            activebackground=self.t["accent"], relief="flat", padx=12, pady=5,
            font=("Segoe UI", 9), command=self._browse_exe,
        ).pack(side="right")

        # Optional custom note
        note_row = tk.Frame(step2, bg=self.t["card"])
        note_row.pack(fill="x", pady=(12, 0))
        tk.Label(note_row, text="Подпись (необяз.):", bg=self.t["card"], fg=self.t["muted"], font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))
        self.var_note = tk.StringVar(value=self.bind.get("note", ""))
        tk.Entry(
            note_row, textvariable=self.var_note, bg=self.t["bg"], fg=self.t["text"],
            insertbackground=self.t["text"], relief="flat", font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, ipady=4)

        self.lbl_status = tk.Label(step2, text="", bg=self.t["card"], fg=self.t["amber"], font=("Segoe UI", 9, "bold"))
        self.lbl_status.pack(anchor="w", pady=(8, 0))

        self._on_action_change()

        # Footer
        foot = tk.Frame(self, bg=self.t["panel"], padx=16, pady=10)
        foot.pack(fill="x")
        tk.Button(
            foot, text="Отмена", bg=self.t["card_alt"], fg=self.t["text"],
            relief="flat", padx=14, pady=6, font=("Segoe UI", 9), command=self._on_close,
        ).pack(side="right", padx=(8, 0))
        tk.Button(
            foot, text="💾 Сохранить бинд", bg=self.t["accent"], fg=self.t["btn_fg"],
            activebackground=self.t["accent_hover"], relief="flat", padx=16, pady=6,
            font=("Segoe UI", 9, "bold"), command=self._save,
        ).pack(side="right")

    def _on_action_change(self, _e=None):
        aid = ACTION_TITLE_TO_ID.get(self.var_action.get(), "shortcut")
        self.shortcut_box.pack_forget()
        self.launch_box.pack_forget()
        if aid == "shortcut":
            self.shortcut_box.pack(fill="x")
        elif aid == "launch":
            self.launch_box.pack(fill="x")

    def _apply_quick_shortcut(self, _e=None):
        sel = self.var_quick.get()
        for title, combo in QUICK_SHORTCUTS:
            if title == sel:
                self.var_combo.set(combo)
                break

    def _browse_exe(self):
        p = filedialog.askopenfilename(
            parent=self,
            title="Выбери программу",
            filetypes=[("Программы (*.exe;*.bat;*.lnk)", "*.exe;*.bat;*.lnk"), ("Все файлы", "*.*")],
        )
        if p:
            self.var_path.set(os.path.normpath(p))

    def _capture_trigger(self):
        self.btn_cap_trigger.config(text="Нажми кнопку...", bg=self.t["amber"], fg="#111111")
        self.lbl_status.config(text="Нажми нужную кнопку на мышке или клавиатуре (Esc — отмена)...")

        def on_key(kname: str):
            def _apply():
                if not self.winfo_exists():
                    return
                self.btn_cap_trigger.config(text="🎯 Поймать клавишу", bg=self.t["card_alt"], fg=self.t["text"])
                self.lbl_status.config(text="")
                if kname != "Esc":
                    self.var_key.set(kname)
            self.app.root.after(0, _apply)

        self.app.capture_mode = "single"
        self.app.capture_callback = on_key

    def _capture_combo(self):
        self.btn_rec_combo.config(text="Жми хоткей...", bg=self.t["amber"], fg="#111111")
        self.lbl_status.config(text="Зажми модификаторы (Win/Ctrl/Alt/Shift) и нажми основную клавишу (Esc — отмена)...")

        def on_combo(combo_str: str):
            def _apply():
                if not self.winfo_exists():
                    return
                self.btn_rec_combo.config(text="🎙️ Записать хоткей", bg=self.t["accent"], fg=self.t["btn_fg"])
                self.lbl_status.config(text="")
                if combo_str != "Esc":
                    self.var_combo.set(combo_str)
            self.app.root.after(0, _apply)

        self.app.capture_mode = "combo"
        self.app.capture_callback = on_combo

    def _save(self):
        self.app.capture_callback = None
        key_name = self.var_key.get().strip()
        if not key_name or resolve_vk(key_name) is None:
            messagebox.showwarning(APP_NAME, "Выбери корректную клавишу-триггер.", parent=self)
            return
        if key_name == self.app.cfg.get("switch_key"):
            messagebox.showwarning(APP_NAME, f"Клавиша {key_name} уже занята переключением профилей!", parent=self)
            return

        aid = ACTION_TITLE_TO_ID.get(self.var_action.get(), "shortcut")
        val = ""
        if aid == "shortcut":
            val = self.var_combo.get().strip()
            if not parse_combo(val):
                messagebox.showwarning(APP_NAME, "Укажи корректную комбинацию клавиш (например: Win + Ctrl + Right или Ctrl + B).", parent=self)
                return
        elif aid == "launch":
            val = self.var_path.get().strip()
            if not val:
                messagebox.showwarning(APP_NAME, "Укажи путь к программе.", parent=self)
                return

        entry = {
            "key": key_name,
            "action": aid,
            "value": val,
            "note": self.var_note.get().strip(),
        }

        prof = self.app.cfg["profiles"][self.profile_idx]
        binds = prof.setdefault("bindings", [])
        if self.is_new:
            # Replace if same key already exists in this profile, or append
            existing_idx = next((i for i, b in enumerate(binds) if b.get("key") == key_name), None)
            if existing_idx is not None:
                binds[existing_idx] = entry
            else:
                binds.append(entry)
        else:
            binds[self.bind_idx] = entry

        save_config(self.app.cfg)
        self.app.refresh_ui()
        cmd_txt, _ = describe_bind(entry)
        self.app.hud.show(f"✅ Бинд сохранён: {key_name}", cmd_txt)
        self.destroy()

    def _on_close(self):
        self.app.capture_callback = None
        self.destroy()


class MouseHubApp:
    def __init__(self, start_minimized: bool = False):
        self.cfg = load_config()
        self.icon_img = create_tray_icon()
        self.hook_id = None
        self.hook_proc = None
        self.hook_thread_id = None
        self.snipper_open = False
        self.last_press: dict[int, float] = {}
        self.capture_callback = None
        self.capture_mode = "single"

        self.root = tk.Tk()
        self.root.title(f"MouseHub v{APP_VERSION}")
        self.root.geometry("920x600")
        self.root.minsize(820, 520)
        if ICON_PATH.exists():
            try:
                self.root.iconbitmap(str(ICON_PATH))
            except Exception:
                pass
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.tray = None
        self.hud = FloatingHUD(self.root, self.theme())
        self.build_ui()
        self.refresh_ui()

        self.start_hook_thread()
        self.start_udp_listener()
        self.start_tray()

        if start_minimized:
            self.root.withdraw()

    def theme(self) -> dict[str, str]:
        return THEMES.get(self.cfg.get("theme", "violet"), THEMES["violet"])

    def active_idx(self) -> int:
        return int(self.cfg.get("active_profile_index", 0)) % len(self.cfg["profiles"])

    def active_profile(self) -> dict:
        return self.cfg["profiles"][self.active_idx()]

    def build_ui(self):
        for w in self.root.winfo_children():
            if w is self.hud.win:
                continue
            w.destroy()

        t = self.theme()
        self.root.configure(bg=t["bg"])

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TCombobox", fieldbackground=t["bg"], background=t["card_alt"], foreground=t["text"], arrowcolor=t["text"])
        style.map("TCombobox", fieldbackground=[("readonly", t["bg"])], foreground=[("readonly", t["text"])])

        # --- Top Header Bar ---
        hdr = tk.Frame(self.root, bg=t["panel"], height=58)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        tk.Label(hdr, text="🖱️ MouseHub", bg=t["panel"], fg=t["text"], font=("Segoe UI", 14, "bold")).pack(side="left", padx=(16, 6))
        tk.Label(hdr, text=f"v{APP_VERSION}", bg=t["card_alt"], fg=t["accent_soft"], font=("Consolas", 9, "bold"), padx=6, pady=2).pack(side="left", padx=(0, 14))

        # Switch profile key selector right in the header
        tk.Label(hdr, text="Смена профиля:", bg=t["panel"], fg=t["muted"], font=("Segoe UI", 9)).pack(side="left")
        self.var_sw = tk.StringVar(value=self.cfg.get("switch_key", "F16"))
        cb_sw = ttk.Combobox(hdr, textvariable=self.var_sw, values=TRIGGER_KEY_CHOICES, width=9, state="readonly")
        cb_sw.pack(side="left", padx=6)
        cb_sw.bind("<<ComboboxSelected>>", self._on_switch_key_changed)

        self.btn_cap_sw = tk.Button(
            hdr, text="🎯", bg=t["card_alt"], fg=t["text"], activebackground=t["accent"],
            relief="flat", padx=7, pady=3, font=("Segoe UI", 9), command=self._capture_switch_key,
        )
        self.btn_cap_sw.pack(side="left", padx=(0, 10))

        # Right side of header: Theme switcher + Minimize
        tk.Button(
            hdr, text="В трей", bg=t["bg"], fg=t["muted"], activebackground=t["card_alt"],
            relief="flat", padx=10, pady=4, font=("Segoe UI", 9), command=self.hide_window,
        ).pack(side="right", padx=(6, 14))

        self.var_theme = tk.StringVar(value=t["name"])
        cb_th = ttk.Combobox(hdr, textvariable=self.var_theme, values=THEME_NAMES, width=15, state="readonly")
        cb_th.pack(side="right", padx=6)
        cb_th.bind("<<ComboboxSelected>>", self._on_theme_changed)
        tk.Label(hdr, text="Тема:", bg=t["panel"], fg=t["muted"], font=("Segoe UI", 9)).pack(side="right")

        # --- Main Two-Column Body ---
        main = tk.Frame(self.root, bg=t["bg"], padx=14, pady=12)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=0, minsize=255)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        # LEFT COLUMN: Profiles list (click to activate!)
        left = tk.Frame(main, bg=t["panel"], padx=10, pady=10, highlightbackground=t["border"], highlightthickness=1)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        l_hdr = tk.Frame(left, bg=t["panel"])
        l_hdr.pack(fill="x", pady=(0, 8))
        tk.Label(l_hdr, text="Профили", bg=t["panel"], fg=t["text"], font=("Segoe UI", 11, "bold")).pack(side="left")
        tk.Button(
            l_hdr, text="+ Создать", bg=t["accent"], fg=t["btn_fg"], activebackground=t["accent_hover"],
            relief="flat", padx=10, pady=3, font=("Segoe UI", 9, "bold"), command=self.add_profile,
        ).pack(side="right")

        tk.Label(left, text="Нажми на профиль, чтобы выбрать", bg=t["panel"], fg=t["muted"], font=("Segoe UI", 8)).pack(anchor="w", pady=(0, 6))

        # Scrollable profile list
        p_wrap = tk.Frame(left, bg=t["panel"])
        p_wrap.pack(fill="both", expand=True)
        self.p_canvas = tk.Canvas(p_wrap, bg=t["panel"], highlightthickness=0, bd=0, width=225)
        p_sb = ttk.Scrollbar(p_wrap, orient="vertical", command=self.p_canvas.yview)
        self.profiles_frame = tk.Frame(self.p_canvas, bg=t["panel"])
        self.profiles_frame.bind("<Configure>", lambda _e: self.p_canvas.configure(scrollregion=self.p_canvas.bbox("all")))
        self.p_win = self.p_canvas.create_window((0, 0), window=self.profiles_frame, anchor="nw")
        self.p_canvas.bind("<Configure>", lambda e: self.p_canvas.itemconfig(self.p_win, width=e.width))
        self.p_canvas.configure(yscrollcommand=p_sb.set)
        self.p_canvas.pack(side="left", fill="both", expand=True)
        p_sb.pack(side="right", fill="y")

        # RIGHT COLUMN: Selected profile settings + binds list
        right = tk.Frame(main, bg=t["panel"], padx=14, pady=12, highlightbackground=t["border"], highlightthickness=1)
        right.grid(row=0, column=1, sticky="nsew")

        # Profile inline header editor
        r_top = tk.Frame(right, bg=t["panel"])
        r_top.pack(fill="x", pady=(0, 8))

        self.var_prof_icon = tk.StringVar()
        cb_ico = ttk.Combobox(r_top, textvariable=self.var_prof_icon, values=PROFILE_ICONS, width=3)
        cb_ico.pack(side="left", padx=(0, 6))
        cb_ico.bind("<<ComboboxSelected>>", self._save_profile_meta)

        self.var_prof_name = tk.StringVar()
        ent_name = tk.Entry(
            r_top, textvariable=self.var_prof_name, bg=t["bg"], fg=t["text"],
            insertbackground=t["text"], relief="flat", font=("Segoe UI", 12, "bold"), width=24,
        )
        ent_name.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))
        ent_name.bind("<FocusOut>", self._save_profile_meta)
        ent_name.bind("<Return>", self._save_profile_meta)

        self.btn_del_prof = tk.Button(
            r_top, text="🗑️ Удалить", bg=t["bg"], fg=t["red"], activebackground=t["card_alt"],
            relief="flat", padx=10, pady=4, font=("Segoe UI", 9), command=self.delete_active_profile,
        )
        self.btn_del_prof.pack(side="right")

        # Passthrough toggle + "+ Добавить бинд" button
        r_bar = tk.Frame(right, bg=t["panel"])
        r_bar.pack(fill="x", pady=(0, 10))

        self.var_pass = tk.BooleanVar()
        tk.Checkbutton(
            r_bar, text="Не перехватывать клавиши (игровой режим / passthrough)",
            variable=self.var_pass, bg=t["panel"], fg=t["muted"], selectcolor=t["bg"],
            activebackground=t["panel"], activeforeground=t["text"], font=("Segoe UI", 9),
            command=self._save_profile_meta,
        ).pack(side="left")

        self.btn_add_bind = tk.Button(
            r_bar, text="＋ Добавить бинд", bg=t["accent"], fg=t["btn_fg"],
            activebackground=t["accent_hover"], relief="flat", padx=14, pady=6,
            font=("Segoe UI", 10, "bold"), command=self.add_bind,
        )
        self.btn_add_bind.pack(side="right")

        # Divider
        tk.Frame(right, bg=t["border"], height=1).pack(fill="x", pady=(0, 10))

        # Scrollable binds list
        b_wrap = tk.Frame(right, bg=t["panel"])
        b_wrap.pack(fill="both", expand=True)
        self.b_canvas = tk.Canvas(b_wrap, bg=t["panel"], highlightthickness=0, bd=0)
        b_sb = ttk.Scrollbar(b_wrap, orient="vertical", command=self.b_canvas.yview)
        self.binds_frame = tk.Frame(self.b_canvas, bg=t["panel"])
        self.binds_frame.bind("<Configure>", lambda _e: self.b_canvas.configure(scrollregion=self.b_canvas.bbox("all")))
        self.b_win = self.b_canvas.create_window((0, 0), window=self.binds_frame, anchor="nw")
        self.b_canvas.bind("<Configure>", lambda e: self.b_canvas.itemconfig(self.b_win, width=e.width))
        self.b_canvas.configure(yscrollcommand=b_sb.set)
        self.b_canvas.pack(side="left", fill="both", expand=True)
        b_sb.pack(side="right", fill="y")

        # Footer bar
        foot = tk.Frame(self.root, bg=t["panel"], padx=16, pady=8)
        foot.pack(fill="x")
        self.var_startup = tk.BooleanVar(value=is_startup_enabled())
        tk.Checkbutton(
            foot, text="Автозапуск с Windows (свёрнутым в трей)",
            variable=self.var_startup, bg=t["panel"], fg=t["text"], selectcolor=t["bg"],
            activebackground=t["panel"], activeforeground=t["text"], font=("Segoe UI", 9),
            command=self.toggle_startup,
        ).pack(side="left")

        tk.Label(
            foot, text="Клик по профилю слева переключает его • «＋ Добавить бинд» — клавиша и команда",
            bg=t["panel"], fg=t["muted"], font=("Segoe UI", 9),
        ).pack(side="right")

    def refresh_ui(self):
        t = self.theme()
        act_idx = self.active_idx()
        prof = self.active_profile()

        # Refresh left profiles list
        for w in self.profiles_frame.winfo_children():
            w.destroy()

        for idx, p in enumerate(self.cfg["profiles"]):
            is_act = idx == act_idx
            bg = t["card_active"] if is_act else t["card"]
            border = t["accent"] if is_act else t["border"]
            outer = tk.Frame(self.profiles_frame, bg=border, padx=2 if is_act else 1, pady=2 if is_act else 1, cursor="hand2")
            outer.pack(fill="x", pady=4)

            card = tk.Frame(outer, bg=bg, padx=10, pady=9, cursor="hand2")
            card.pack(fill="x")

            row = tk.Frame(card, bg=bg, cursor="hand2")
            row.pack(fill="x")

            dot = "● " if is_act else "   "
            l_title = tk.Label(
                row, text=f"{dot}{p.get('icon', '⚡')} {p.get('name', 'Профиль')}",
                bg=bg, fg=t["text"], font=("Segoe UI", 10, "bold" if is_act else "normal"),
                anchor="w", cursor="hand2",
            )
            l_title.pack(side="left", fill="x", expand=True)

            cnt = len(p.get("bindings", []))
            sub_txt = "игровой (passthrough)" if p.get("passthrough") else (f"биндов: {cnt}" if cnt else "пустой")
            l_sub = tk.Label(card, text="     " + sub_txt, bg=bg, fg=t["accent_soft"] if is_act else t["muted"], font=("Segoe UI", 8), anchor="w", cursor="hand2")
            l_sub.pack(fill="x", pady=(2, 0))

            for w_click in (outer, card, row, l_title, l_sub):
                w_click.bind("<Button-1>", lambda _e, i=idx: self.select_profile(i, show_hud=False))

        # Refresh right profile meta
        self.var_prof_icon.set(prof.get("icon", "⚡"))
        self.var_prof_name.set(prof.get("name", "Профиль"))
        self.var_pass.set(bool(prof.get("passthrough", False)))
        self.btn_del_prof.configure(state="normal" if len(self.cfg["profiles"]) > 1 else "disabled")
        self.btn_add_bind.configure(state="disabled" if prof.get("passthrough") else "normal")

        # Refresh right binds list
        for w in self.binds_frame.winfo_children():
            w.destroy()

        if prof.get("passthrough"):
            empty = tk.Frame(self.binds_frame, bg=t["card"], padx=20, pady=28)
            empty.pack(fill="x", pady=10)
            tk.Label(empty, text="🎮 Включён игровой режим (passthrough)", bg=t["card"], fg=t["text"], font=("Segoe UI", 11, "bold")).pack()
            tk.Label(empty, text="Все доп. кнопки мыши пропускаются напрямую в игры и не перехватываются MouseHub.", bg=t["card"], fg=t["muted"], font=("Segoe UI", 9)).pack(pady=(4, 0))
        else:
            binds = prof.get("bindings", [])
            if not binds:
                empty = tk.Frame(self.binds_frame, bg=t["card"], padx=20, pady=32)
                empty.pack(fill="x", pady=10)
                tk.Label(empty, text="В этом профиле пока нет биндов", bg=t["card"], fg=t["text"], font=("Segoe UI", 11, "bold")).pack()
                tk.Label(
                    empty,
                    text="Нажми «＋ Добавить бинд», выбери клавишу (например F13) и команду (например Win + Ctrl + →).",
                    bg=t["card"], fg=t["muted"], font=("Segoe UI", 9),
                ).pack(pady=(4, 12))
                tk.Button(
                    empty, text="＋ Добавить первый бинд", bg=t["accent"], fg=t["btn_fg"],
                    activebackground=t["accent_hover"], relief="flat", padx=16, pady=7,
                    font=("Segoe UI", 10, "bold"), command=self.add_bind,
                ).pack()
            else:
                for b_idx, b in enumerate(binds):
                    row = tk.Frame(self.binds_frame, bg=t["card"], padx=12, pady=10, highlightbackground=t["border"], highlightthickness=1)
                    row.pack(fill="x", pady=4)

                    # Trigger key badge
                    tk.Label(
                        row, text=b.get("key", "?"), bg=t["bg"], fg=t["accent_soft"],
                        font=("Consolas", 11, "bold"), width=9, pady=4,
                    ).pack(side="left", padx=(0, 10))

                    tk.Label(row, text="→", bg=t["card"], fg=t["muted"], font=("Segoe UI", 11, "bold")).pack(side="left", padx=(0, 10))

                    cmd_main, cmd_note = describe_bind(b)
                    info_col = tk.Frame(row, bg=t["card"])
                    info_col.pack(side="left", fill="x", expand=True)
                    tk.Label(info_col, text=cmd_main, bg=t["card"], fg=t["text"], font=("Consolas", 10, "bold"), anchor="w").pack(fill="x")
                    if cmd_note:
                        tk.Label(info_col, text=cmd_note, bg=t["card"], fg=t["muted"], font=("Segoe UI", 8), anchor="w").pack(fill="x")

                    tk.Button(
                        row, text="✕", bg=t["bg"], fg=t["red"], activebackground=t["card_alt"],
                        relief="flat", padx=8, pady=4, font=("Segoe UI", 9, "bold"),
                        command=lambda bi=b_idx: self.delete_bind(bi),
                    ).pack(side="right", padx=(6, 0))

                    tk.Button(
                        row, text="✏️", bg=t["card_alt"], fg=t["text"], activebackground=t["accent"],
                        relief="flat", padx=9, pady=4, font=("Segoe UI", 9),
                        command=lambda bi=b_idx: self.edit_bind(bi),
                    ).pack(side="right")

        if self.tray:
            self.tray.title = f"MouseHub — {prof.get('icon', '⚡')} {prof.get('name', 'Профиль')}"

    def _on_theme_changed(self, _e=None):
        tid = THEME_NAME_TO_ID.get(self.var_theme.get(), "violet")
        self.cfg["theme"] = tid
        save_config(self.cfg)
        self.hud.apply_theme(self.theme())
        self.build_ui()
        self.refresh_ui()
        self.hud.show(f"Тема: {self.theme()['name']}", "Оформление обновлено")

    def _on_switch_key_changed(self, _e=None):
        self.cfg["switch_key"] = self.var_sw.get()
        save_config(self.cfg)
        self.hud.show(f"Смена профиля: {self.cfg['switch_key']}", "Готово к работе")

    def _capture_switch_key(self):
        t = self.theme()
        self.btn_cap_sw.config(text="...", bg=t["amber"], fg="#111111")
        self.hud.show("Нажми кнопку смены профиля", "Esc — отмена", t["amber"])

        def on_key(kname: str):
            def _apply():
                self.btn_cap_sw.config(text="🎯", bg=self.theme()["card_alt"], fg=self.theme()["text"])
                if kname != "Esc":
                    self.var_sw.set(kname)
                    self.cfg["switch_key"] = kname
                    save_config(self.cfg)
                    self.hud.show(f"Смена профиля: {kname}", "Сохранено")
            self.root.after(0, _apply)

        self.capture_mode = "single"
        self.capture_callback = on_key

    def _save_profile_meta(self, _e=None):
        prof = self.active_profile()
        new_name = self.var_prof_name.get().strip() or prof.get("name", "Профиль")
        prof["name"] = new_name
        prof["icon"] = self.var_prof_icon.get().strip() or "⚡"
        prof["passthrough"] = bool(self.var_pass.get())
        save_config(self.cfg)
        self.refresh_ui()
        self.rebuild_tray_menu()

    def add_profile(self):
        num = len(self.cfg["profiles"]) + 1
        new_prof = {
            "id": f"profile_{int(time.time())}",
            "name": f"Профиль {num}",
            "icon": "⚡",
            "passthrough": False,
            "bindings": [],
        }
        self.cfg["profiles"].append(new_prof)
        self.cfg["active_profile_index"] = len(self.cfg["profiles"]) - 1
        save_config(self.cfg)
        self.refresh_ui()
        self.rebuild_tray_menu()

    def delete_active_profile(self):
        if len(self.cfg["profiles"]) <= 1:
            return
        prof = self.active_profile()
        if messagebox.askyesno(APP_NAME, f"Удалить профиль «{prof['name']}»?", parent=self.root):
            self.cfg["profiles"].pop(self.active_idx())
            self.cfg["active_profile_index"] = self.active_idx() % len(self.cfg["profiles"])
            save_config(self.cfg)
            self.refresh_ui()
            self.rebuild_tray_menu()

    def add_bind(self):
        BindEditorDialog(self, self.active_idx(), None)

    def edit_bind(self, bind_idx: int):
        BindEditorDialog(self, self.active_idx(), bind_idx)

    def delete_bind(self, bind_idx: int):
        prof = self.active_profile()
        if 0 <= bind_idx < len(prof.get("bindings", [])):
            prof["bindings"].pop(bind_idx)
            save_config(self.cfg)
            self.refresh_ui()

    def select_profile(self, idx: int, show_hud: bool = True):
        self.cfg["active_profile_index"] = idx % len(self.cfg["profiles"])
        save_config(self.cfg)
        p = self.active_profile()
        if show_hud:
            binds = p.get("bindings", [])
            if p.get("passthrough"):
                sub = "Игровой режим (без перехвата)"
            elif binds:
                sub = "  |  ".join(f"{b['key']}: {describe_bind(b)[0]}" for b in binds[:3])
            else:
                sub = "Пустой профиль"
            self.hud.show(f"{p.get('icon', '⚡')} {p.get('name', 'Профиль')}", sub, duration_ms=2200)
        self.root.after(0, self.refresh_ui)

    def select_profile_by_id(self, prof_id: str):
        for i, p in enumerate(self.cfg["profiles"]):
            if p.get("id") == prof_id or p.get("name", "").lower() == prof_id:
                self.select_profile(i, show_hud=True)
                return

    def start_udp_listener(self):
        def _loop():
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", 18995))
                while True:
                    data, _ = sock.recvfrom(256)
                    msg = data.decode("utf-8", errors="ignore").strip().lower()
                    if msg.startswith("profile:"):
                        pid = msg.split(":", 1)[1].strip()
                        self.root.after(0, lambda p=pid: self.select_profile_by_id(p))
            except Exception:
                pass

        threading.Thread(target=_loop, daemon=True).start()

    def cycle_profile(self):
        nxt = (self.active_idx() + 1) % len(self.cfg["profiles"])
        self.select_profile(nxt, show_hud=True)

    def trigger_ocr(self):
        if self.snipper_open:
            return
        self.snipper_open = True

        def _open():
            def on_crop(cropped):
                self.snipper_open = False
                if cropped is None:
                    return
                threading.Thread(target=self._run_ocr_worker, args=(cropped,), daemon=True).start()

            try:
                ScreenSnipper(self.root, on_crop)
            except Exception as e:
                self.snipper_open = False
                self.hud.show("Ошибка OCR", str(e)[:60], self.theme()["red"])

        self.root.after(0, _open)

    def _run_ocr_worker(self, cropped_img):
        t = self.theme()
        try:
            text = recognize_pil_image(cropped_img)
            if text.strip():
                copy_to_clipboard(text)
                one_line = " ".join(text.split())
                preview = one_line[:65] + ("…" if len(one_line) > 65 else "")
                self.hud.show(f"✅ OCR скопирован ({len(text)} симв.)", preview, t["green"], duration_ms=2600)
            else:
                self.hud.show("OCR: текст не найден", "Выдели область чуть крупнее", t["amber"], duration_ms=2000)
        except Exception as e:
            self.hud.show("Ошибка OCR", str(e)[:70], t["red"], duration_ms=2500)

    def execute_bind(self, bind: dict):
        t = self.theme()
        act = bind.get("action", "shortcut")
        val = bind.get("value", "")

        if act == "shortcut":
            send_combo(val)
            self.hud.show(f"⌨️ {format_combo_pretty(val)}", bind.get("note", ""), t["accent"], duration_ms=1000)
        elif act == "desktop_cycle":
            title, sub = switch_virtual_desktop_cycle()
            self.hud.show(title, sub, t["blue"], duration_ms=1400)
        elif act == "ocr":
            self.trigger_ocr()
        elif act == "topmost":
            state, title = toggle_active_window_topmost()
            if state == "pinned":
                self.hud.show("📌 Закреплено поверх окон", title, t["green"], duration_ms=1800)
            elif state == "unpinned":
                self.hud.show("📍 Откреплено", title, t["muted"], duration_ms=1500)
            else:
                self.hud.show("⚠ Не удалось закрепить", title, t["amber"], duration_ms=2000)
        elif act == "fix_taskbar":
            title, sub = fix_windows_taskbar()
            self.hud.show(title, sub, t["green"], duration_ms=1500)
        elif act == "media_play_pause":
            send_vks([VK_MAP["MediaPlayPause"]], pre_delay=0.01)
            self.hud.show("⏯️ Пауза / Плей", "", t["accent"], duration_ms=900)
        elif act == "media_next":
            send_vks([VK_MAP["MediaNext"]], pre_delay=0.01)
            self.hud.show("⏭️ Следующий трек", "", t["accent"], duration_ms=900)
        elif act == "media_prev":
            send_vks([VK_MAP["MediaPrev"]], pre_delay=0.01)
            self.hud.show("⏮️ Предыдущий трек", "", t["accent"], duration_ms=900)
        elif act == "volume_mute":
            send_vks([VK_MAP["VolumeMute"]], pre_delay=0.01)
            self.hud.show("🔇 Звук переключён", "", t["accent"], duration_ms=900)
        elif act == "launch":
            if val and os.path.exists(val):
                subprocess.Popen([val])
                self.hud.show(f"🚀 {Path(val).stem}", bind.get("note", ""), t["blue"], duration_ms=1200)
            else:
                self.hud.show("Файл не найден", val, t["red"], duration_ms=2200)

    def start_hook_thread(self):
        def _hook_loop():
            self.hook_thread_id = kernel32.GetCurrentThreadId()

            def low_level_proc(nCode, wParam, lParam):
                if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if not (kb.flags & LLKHF_INJECTED):
                        vk = kb.vkCode

                        # Live key / combo capture mode
                        cb = self.capture_callback
                        if cb is not None:
                            if vk == 0x1B:  # Esc cancels capture
                                self.capture_callback = None
                                cb("Esc")
                                return 1
                            if self.capture_mode == "combo":
                                if vk in MODIFIER_VKS:
                                    return 1  # wait for non-modifier key while holding modifiers
                                kname = VK_TO_NAME.get(vk)
                                if kname:
                                    mods = []
                                    if is_vk_down(0x5B) or is_vk_down(0x5C):
                                        mods.append("Win")
                                    if is_vk_down(0x11) or is_vk_down(0xA2) or is_vk_down(0xA3):
                                        mods.append("Ctrl")
                                    if is_vk_down(0x12) or is_vk_down(0xA4) or is_vk_down(0xA5):
                                        mods.append("Alt")
                                    if is_vk_down(0x10) or is_vk_down(0xA0) or is_vk_down(0xA1):
                                        mods.append("Shift")
                                    combo_str = " + ".join(mods + [kname])
                                    self.capture_callback = None
                                    cb(combo_str)
                                    return 1
                            else:
                                kname = VK_TO_NAME.get(vk)
                                if kname:
                                    self.capture_callback = None
                                    cb(kname)
                                    return 1

                        sw_vk = resolve_vk(self.cfg.get("switch_key", "F16")) or 0x7F
                        now = time.monotonic()

                        if vk == sw_vk:
                            if now - self.last_press.get(vk, 0) > 0.22:
                                self.last_press[vk] = now
                                threading.Thread(target=self.cycle_profile, daemon=True).start()
                            return 1

                        prof = self.active_profile()
                        if not prof.get("passthrough", False):
                            for b in prof.get("bindings", []):
                                kvk = resolve_vk(b.get("key", ""))
                                if kvk and vk == kvk:
                                    if now - self.last_press.get(vk, 0) > 0.18:
                                        self.last_press[vk] = now
                                        threading.Thread(target=self.execute_bind, args=(dict(b),), daemon=True).start()
                                    return 1

                return user32.CallNextHookEx(self.hook_id, nCode, wParam, lParam)

            self.hook_proc = HOOKPROC(low_level_proc)
            self.hook_id = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self.hook_proc, 0, 0)
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if self.hook_id:
                user32.UnhookWindowsHookEx(self.hook_id)
                self.hook_id = None

        threading.Thread(target=_hook_loop, daemon=True).start()

    def toggle_startup(self):
        try:
            set_startup_enabled(self.var_startup.get())
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Ошибка автозапуска: {e}", parent=self.root)
            self.var_startup.set(is_startup_enabled())

    def show_window(self, *_args):
        self.root.after(0, self._do_show)

    def _do_show(self):
        self.refresh_ui()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide_window(self):
        self.root.withdraw()

    def quit_app(self, *_args):
        if self.hook_thread_id:
            user32.PostThreadMessageW(self.hook_thread_id, 0x0012, 0, 0)
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.after(0, self.root.destroy)

    def _build_tray_menu(self) -> pystray.Menu:
        def _make_select(profile_index: int):
            return lambda _icon, _item: self.select_profile(profile_index, show_hud=True)

        items = [
            pystray.MenuItem("Открыть MouseHub", self.show_window, default=True),
            pystray.MenuItem("↻ Следующий профиль", lambda _i, _it: self.cycle_profile()),
            pystray.Menu.SEPARATOR,
        ]
        for idx, p in enumerate(self.cfg["profiles"]):
            items.append(
                pystray.MenuItem(
                    f"{p.get('icon', '⚡')} {p.get('name', f'Профиль {idx + 1}')}",
                    _make_select(idx),
                )
            )
        items.extend([
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Выход", self.quit_app),
        ])
        return pystray.Menu(*items)

    def rebuild_tray_menu(self):
        if self.tray:
            self.tray.menu = self._build_tray_menu()
            try:
                self.tray.update_menu()
            except Exception:
                pass

    def start_tray(self):
        self.tray = pystray.Icon(APP_NAME, self.icon_img, "MouseHub", self._build_tray_menu())
        threading.Thread(target=self.tray.run, daemon=True).start()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if not ensure_single_instance():
        sys.exit(0)
    minimized = "--minimized" in sys.argv
    MouseHubApp(start_minimized=minimized).run()
