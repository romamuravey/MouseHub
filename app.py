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
APP_VERSION = "2.0.0"
IS_FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
ICON_PATH = APP_DIR / "mousehub.ico"

BG = "#12101a"
CARD = "#1b1828"
CARD_ALT = "#241f36"
BORDER_DIM = "#2a243f"
ACCENT = "#8b5cf6"
ACCENT_HOVER = "#7c3aed"
ACCENT2 = "#a78bfa"
TEXT = "#f3f0ff"
MUTED = "#a69ec4"
GREEN = "#34d399"
AMBER = "#fbbf24"
BLUE = "#60a5fa"
RED = "#f87171"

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
    "Ctrl": 0xA2,        # VK_LCONTROL
    "LCtrl": 0xA2,
    "RCtrl": 0xA3,
    "Shift": 0xA0,       # VK_LSHIFT
    "LShift": 0xA0,
    "RShift": 0xA1,
    "Alt": 0xA4,         # VK_LMENU
    "LAlt": 0xA4,
    "RAlt": 0xA5,
    "Win": 0x5B,         # VK_LWIN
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
    "minus": 0xBD,
    "plus": 0xBB,
    "equal": 0xBB,
    "comma": 0xBC,
    "period": 0xBE,
    "slash": 0xBF,
    "[": 0xDB,
    "]": 0xDD,
}

# Reverse map for live key capture (prefer clean canonical names)
VK_TO_NAME: dict[int, str] = {}
for _name, _vk in VK_MAP.items():
    if _vk not in VK_TO_NAME:
        VK_TO_NAME[_vk] = _name
# Normalize generic modifier VKs as well
VK_TO_NAME.setdefault(0x11, "Ctrl")
VK_TO_NAME.setdefault(0x10, "Shift")
VK_TO_NAME.setdefault(0x12, "Alt")

# Keys commonly bound to extra mouse buttons in G HUB / Razer / etc.
TRIGGER_KEY_CHOICES = (
    [f"F{i}" for i in range(13, 25)]
    + [f"F{i}" for i in range(1, 13)]
    + ["Pause", "ScrollLock", "Insert", "Home", "End", "PgUp", "PgDn"]
    + [f"Num{i}" for i in range(10)]
    + ["Num/", "Num*", "Num-", "Num+"]
)

# Extended keys requiring KEYEVENTF_EXTENDEDKEY in SendInput
EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24,  # PgUp, PgDn, End, Home
    0x25, 0x26, 0x27, 0x28,  # Left, Up, Right, Down
    0x2C, 0x2D, 0x2E,        # PrtSc, Ins, Del
    0x5B, 0x5C,              # LWin, RWin
    0xA3, 0xA5,              # RCtrl, RAlt
    0x6F,                    # Num/
}

# Built-in action catalog for the UI selector
ACTION_CATALOG = [
    ("none", "— Без действия (не перехватывать)", False, ""),
    ("desktop_cycle", "🔄 Перелистнуть рабочий стол (по кругу)", False, ""),
    ("desktop_next", "🖥️ Следующий рабочий стол (Win+Ctrl+→)", False, ""),
    ("desktop_prev", "🖥️ Предыдущий рабочий стол (Win+Ctrl+←)", False, ""),
    ("task_view", "🗂️ Обзор рабочих столов (Win+Tab)", False, ""),
    ("ocr", "🔍 OCR-скриншот текста → буфер", False, ""),
    ("topmost", "📌 Закрепить окно поверх всех", False, ""),
    ("minimize_all", "🪟 Свернуть / вернуть все окна (Win+D)", False, ""),
    ("fix_taskbar", "🛠️ Починить панель задач (поверх окон)", False, ""),
    ("media_play_pause", "⏯️ Музыка: Пауза / Плей", False, ""),
    ("media_next", "⏭️ Музыка: Следующий трек", False, ""),
    ("media_prev", "⏮️ Музыка: Предыдущий трек", False, ""),
    ("volume_mute", "🔇 Вкл / Выкл звук (Mute)", False, ""),
    ("shortcut", "⌨️ Своя комбинация клавиш...", True, "ctrl+b"),
    ("launch", "🚀 Запустить программу...", True, r"C:\Program Files\Everything\Everything.exe"),
]
ACTION_BY_ID = {a[0]: a for a in ACTION_CATALOG}
ACTION_TITLES = [a[1] for a in ACTION_CATALOG]
TITLE_TO_ACTION_ID = {a[1]: a[0] for a in ACTION_CATALOG}

PROFILE_ICONS = ["🎮", "🎬", "⚡", "🖥️", "🎧", "💻", "🎨", "🌐", "🛠️", "🚀"]
PROFILE_COLORS = [
    ("Изумрудный", "#34d399"),
    ("Янтарный", "#fbbf24"),
    ("Фиолетовый", "#a78bfa"),
    ("Голубой", "#60a5fa"),
    ("Розовый", "#f472b6"),
    ("Коралловый", "#f87171"),
]

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# Explicit 64-bit Win32 signatures (crucial so HWND_TOPMOST = -1 is 64-bit 0xFFFFFFFFFFFFFFFF)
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

# Win32 SendInput structs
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
    parts = [p.strip() for p in combo_str.replace("-", "+").split("+") if p.strip()]
    vks = []
    for p in parts:
        vk = resolve_vk(p)
        if vk is not None:
            vks.append(vk)
    return vks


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
    """Return (current_index_0based, total_desktops) from Windows 10/11 registry."""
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


def switch_virtual_desktop(direction: str) -> tuple[str, str]:
    """Switch Windows virtual desktop: 'next', 'prev', or 'cycle' (wraps around)."""
    cur_idx, total = get_virtual_desktop_info()
    vk_ctrl = VK_MAP["Ctrl"]
    vk_win = VK_MAP["Win"]
    vk_left = VK_MAP["Left"]
    vk_right = VK_MAP["Right"]

    if total == 1:
        return "🖥️ Только 1 рабочий стол", "Нажми Win+Ctrl+D, чтобы создать второй"

    if direction == "cycle":
        if cur_idx is not None and total >= 2:
            if cur_idx < total - 1:
                send_vks([vk_ctrl, vk_win, vk_right])
                return f"🖥️ Рабочий стол {cur_idx + 2} / {total}", "Перелистывание →"
            else:
                # Wrap cleanly from last desktop back to Desktop 1
                steps = cur_idx
                for i in range(steps):
                    send_vks([vk_ctrl, vk_win, vk_left], pre_delay=0.02 if i == 0 else 0.05)
                return f"🖥️ Рабочий стол 1 / {total}", "Перелистывание по кругу ↩"
        # Fallback if registry doesn't expose CurrentVirtualDesktop
        send_vks([vk_ctrl, vk_win, vk_right])
        return "🖥️ Следующий рабочий стол", "Win + Ctrl + →"

    if direction == "next":
        send_vks([vk_ctrl, vk_win, vk_right])
        if cur_idx is not None and total >= 2:
            nxt = min(total, cur_idx + 2)
            return f"🖥️ Рабочий стол {nxt} / {total}", "Вправо (Win+Ctrl+→)"
        return "🖥️ Следующий рабочий стол", "Win + Ctrl + →"

    # direction == "prev"
    send_vks([vk_ctrl, vk_win, vk_left])
    if cur_idx is not None and total >= 2:
        prv = max(1, cur_idx)
        return f"🖥️ Рабочий стол {prv} / {total}", "Влево (Win+Ctrl+←)"
    return "🖥️ Предыдущий рабочий стол", "Win + Ctrl + ←"


def fix_windows_taskbar() -> tuple[str, str]:
    """Lift primary & secondary Windows taskbars back to HWND_TOPMOST."""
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
    root_hwnd = user32.GetAncestor(hwnd, 2)  # GA_ROOT = 2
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


def default_label_for_action(action: str, value: str = "") -> str:
    if action == "shortcut":
        return f"⌨️ {value.upper()}" if value else "⌨️ Комбинация клавиш"
    if action == "launch":
        if value:
            stem = Path(value).stem
            return f"🚀 {stem}"
        return "🚀 Запустить программу"
    info = ACTION_BY_ID.get(action)
    if info:
        return info[1]
    return "— Без действия"


def default_config() -> dict:
    return {
        "switch_key": "F16",
        "action_keys": ["F13", "F14", "F15"],
        "active_profile_index": 0,
        "profiles": [
            {
                "id": "games",
                "name": "Игры",
                "icon": "🎮",
                "color": "#34d399",
                "passthrough": True,
                "desc": "Пустой профиль — доп. кнопки работают как обычные игровые бинды",
                "bindings": {
                    "F13": {"action": "none", "label": "Игровой бинд (не перехватывается)"},
                    "F14": {"action": "none", "label": "Игровой бинд (не перехватывается)"},
                    "F15": {"action": "none", "label": "Игровой бинд (не перехватывается)"},
                },
            },
            {
                "id": "editing",
                "name": "Монтаж (DaVinci)",
                "icon": "🎬",
                "color": "#fbbf24",
                "passthrough": False,
                "desc": "Горячие клавиши монтажа в DaVinci Resolve прямо на доп. кнопках мыши",
                "bindings": {
                    "F13": {"action": "shortcut", "value": "ctrl+b", "label": "✂️ Разрезать клип (Ctrl+B)"},
                    "F14": {"action": "shortcut", "value": "shift+backspace", "label": "🗑️ Удалить со сдвигом (Ripple)"},
                    "F15": {"action": "shortcut", "value": "ctrl+z", "label": "↩️ Отменить (Ctrl+Z)"},
                },
            },
            {
                "id": "qol",
                "name": "QoL (Фишки)",
                "icon": "⚡",
                "color": "#a78bfa",
                "passthrough": False,
                "desc": "OCR-скриншот текста, закрепление окон поверх всех и перелистывание рабочих столов",
                "bindings": {
                    "F13": {"action": "ocr", "label": "🔍 OCR-скриншот текста → буфер"},
                    "F14": {"action": "topmost", "label": "📌 Закрепить окно поверх всех"},
                    "F15": {"action": "desktop_cycle", "label": "🔄 Перелистнуть рабочий стол (по кругу)"},
                },
            },
        ],
    }


def normalize_config(cfg: dict) -> dict:
    if not isinstance(cfg.get("profiles"), list) or not cfg["profiles"]:
        return default_config()
    if "switch_key" not in cfg or not resolve_vk(str(cfg["switch_key"])):
        cfg["switch_key"] = "F16"
    if not isinstance(cfg.get("action_keys"), list) or not cfg["action_keys"]:
        inferred = []
        for p in cfg["profiles"]:
            for k in p.get("bindings", {}).keys():
                if k not in inferred and resolve_vk(k) is not None:
                    inferred.append(k)
        cfg["action_keys"] = inferred or ["F13", "F14", "F15"]
    # Ensure every profile has entries for all configured action_keys
    for p in cfg["profiles"]:
        binds = p.setdefault("bindings", {})
        for k in cfg["action_keys"]:
            if k not in binds:
                binds[k] = {"action": "none", "label": "— Без действия"}
    cfg["active_profile_index"] = int(cfg.get("active_profile_index", 0)) % len(cfg["profiles"])
    return cfg


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            if "profiles" in d and "switch_key" in d:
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


class FloatingHUD:
    """Click-through, non-activating HUD pill shown briefly on primary monitor."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.93)
        self.win.configure(bg=ACCENT)

        inner = tk.Frame(self.win, bg="#151221", padx=20, pady=10)
        inner.pack(padx=2, pady=2)

        self.lbl_title = tk.Label(inner, text="", bg="#151221", fg=TEXT, font=("Segoe UI", 13, "bold"))
        self.lbl_title.pack()
        self.lbl_sub = tk.Label(inner, text="", bg="#151221", fg=MUTED, font=("Segoe UI", 9))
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

    def show(self, title: str, subtitle: str = "", border_color: str = ACCENT, duration_ms: int = 2100):
        def _do():
            if self._hide_job:
                self.root.after_cancel(self._hide_job)
            self.win.configure(bg=border_color)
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


class KeysDialog(tk.Toplevel):
    """Configure switch key and custom action button keys (with live key capture)."""

    def __init__(self, app: "MouseHubApp"):
        super().__init__(app.root)
        self.app = app
        self.title("Настройка клавиш мыши / триггеров")
        self.configure(bg=BG)
        self.geometry("540x430")
        self.minsize(500, 380)
        self.transient(app.root)
        self.grab_set()

        self.switch_var = tk.StringVar(value=app.cfg.get("switch_key", "F16"))
        self.action_keys: list[str] = list(app.cfg.get("action_keys", ["F13", "F14", "F15"]))
        self.key_vars: list[tk.StringVar] = []
        self.capturing_target = None

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        hdr = tk.Frame(self, bg=CARD, padx=16, pady=12)
        hdr.pack(fill="x")
        tk.Label(hdr, text="⌨️ Настройка клавиш-триггеров", bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(
            hdr,
            text="Укажи клавиши, на которые забинжены доп. кнопки мыши (можно «Поймать» живым нажатием).",
            bg=CARD, fg=MUTED, font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(2, 0))

        body = tk.Frame(self, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)

        # Switch key row
        sw_card = tk.Frame(body, bg=CARD, padx=12, pady=10)
        sw_card.pack(fill="x", pady=(0, 12))
        tk.Label(sw_card, text="Переключение профиля:", bg=CARD, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Combobox(sw_card, textvariable=self.switch_var, values=TRIGGER_KEY_CHOICES, width=10, state="readonly").pack(side="left", padx=10)
        self.btn_cap_sw = tk.Button(
            sw_card, text="🎯 Поймать", bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
            relief="flat", padx=10, pady=3, font=("Segoe UI", 9),
            command=lambda: self._start_capture("switch", self.btn_cap_sw),
        )
        self.btn_cap_sw.pack(side="right")

        # Action keys list header
        top_row = tk.Frame(body, bg=BG)
        top_row.pack(fill="x", pady=(0, 6))
        tk.Label(top_row, text="Кнопки действий (используются во всех профилях):", bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Button(
            top_row, text="+ Добавить кнопку", bg=ACCENT, fg=TEXT, activebackground=ACCENT_HOVER,
            relief="flat", padx=10, pady=3, font=("Segoe UI", 9, "bold"), command=self._add_slot,
        ).pack(side="right")

        self.slots_frame = tk.Frame(body, bg=BG)
        self.slots_frame.pack(fill="both", expand=True)
        self._render_slots()

        self.lbl_hint = tk.Label(body, text="", bg=BG, fg=AMBER, font=("Segoe UI", 9, "bold"))
        self.lbl_hint.pack(anchor="w", pady=(6, 0))

        # Footer buttons
        foot = tk.Frame(self, bg=CARD, padx=16, pady=10)
        foot.pack(fill="x")
        tk.Button(
            foot, text="Отмена", bg=CARD_ALT, fg=TEXT, relief="flat", padx=14, pady=6,
            font=("Segoe UI", 9), command=self._on_close,
        ).pack(side="right", padx=(8, 0))
        tk.Button(
            foot, text="💾 Сохранить клавиши", bg=ACCENT, fg=TEXT, activebackground=ACCENT_HOVER,
            relief="flat", padx=16, pady=6, font=("Segoe UI", 9, "bold"), command=self._save,
        ).pack(side="right")

    def _render_slots(self):
        for w in self.slots_frame.winfo_children():
            w.destroy()
        self.key_vars = []

        for idx, k in enumerate(self.action_keys):
            row = tk.Frame(self.slots_frame, bg=CARD, padx=12, pady=8)
            row.pack(fill="x", pady=4)
            tk.Label(row, text=f"Кнопка #{idx + 1}:", bg=CARD, fg=MUTED, font=("Segoe UI", 10), width=11, anchor="w").pack(side="left")
            var = tk.StringVar(value=k)
            self.key_vars.append(var)
            cb = ttk.Combobox(row, textvariable=var, values=TRIGGER_KEY_CHOICES, width=11, state="readonly")
            cb.pack(side="left", padx=6)
            cb.bind("<<ComboboxSelected>>", lambda _e, i=idx, v=var: self._set_slot(i, v.get()))

            btn_cap = tk.Button(
                row, text="🎯 Поймать", bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
                relief="flat", padx=10, pady=3, font=("Segoe UI", 9),
            )
            btn_cap.configure(command=lambda i=idx, b=btn_cap: self._start_capture(i, b))
            btn_cap.pack(side="left", padx=6)

            if len(self.action_keys) > 1:
                tk.Button(
                    row, text="✕", bg=BG, fg=RED, activebackground=CARD_ALT,
                    relief="flat", padx=8, pady=3, font=("Segoe UI", 9, "bold"),
                    command=lambda i=idx: self._remove_slot(i),
                ).pack(side="right")

    def _set_slot(self, idx: int, val: str):
        self.action_keys[idx] = val

    def _add_slot(self):
        if len(self.action_keys) >= 6:
            messagebox.showinfo(APP_NAME, "Максимум 6 кнопок действий для удобства интерфейса.", parent=self)
            return
        used = set(self.action_keys) | {self.switch_var.get()}
        cand = next((k for k in TRIGGER_KEY_CHOICES if k not in used), "F17")
        self.action_keys.append(cand)
        self._render_slots()

    def _remove_slot(self, idx: int):
        if len(self.action_keys) <= 1:
            return
        self.action_keys.pop(idx)
        self._render_slots()

    def _start_capture(self, target, btn: tk.Button):
        self.capturing_target = target
        btn.config(text="Нажми кнопку...", bg=AMBER, fg="#0f0d16")
        self.lbl_hint.config(text="Ожидаю нажатие кнопки на мышке или клавиатуре (Esc — отмена)...")

        def on_key(key_name: str):
            def _apply():
                if not self.winfo_exists():
                    return
                self.lbl_hint.config(text="")
                if key_name == "Esc":
                    self._render_slots()
                    self.btn_cap_sw.config(text="🎯 Поймать", bg=CARD_ALT, fg=TEXT)
                    return
                if target == "switch":
                    self.switch_var.set(key_name)
                    self.btn_cap_sw.config(text="🎯 Поймать", bg=CARD_ALT, fg=TEXT)
                else:
                    self.action_keys[target] = key_name
                    self._render_slots()
            self.app.root.after(0, _apply)

        self.app.capture_callback = on_key

    def _save(self):
        self.app.capture_callback = None
        sw = self.switch_var.get().strip()
        new_keys = [v.get().strip() for v in self.key_vars if v.get().strip()]
        if not new_keys:
            messagebox.showwarning(APP_NAME, "Нужна хотя бы одна кнопка действия.", parent=self)
            return
        if len(set(new_keys)) != len(new_keys):
            messagebox.showwarning(APP_NAME, "Клавиши действий не должны повторяться.", parent=self)
            return
        if sw in new_keys:
            messagebox.showwarning(APP_NAME, f"Клавиша {sw} уже используется для смены профиля — выбери другую.", parent=self)
            return

        old_keys = list(self.app.cfg.get("action_keys", ["F13", "F14", "F15"]))
        # Preserve existing slot assignments by position when renaming a key
        for prof in self.app.cfg["profiles"]:
            old_binds = prof.get("bindings", {})
            new_binds = {}
            for i, nk in enumerate(new_keys):
                if nk in old_binds:
                    new_binds[nk] = old_binds[nk]
                elif i < len(old_keys) and old_keys[i] in old_binds:
                    new_binds[nk] = old_binds[old_keys[i]]
                else:
                    new_binds[nk] = {"action": "none", "label": "— Без действия"}
            prof["bindings"] = new_binds

        self.app.cfg["switch_key"] = sw
        self.app.cfg["action_keys"] = new_keys
        save_config(self.app.cfg)
        self.app.refresh_ui()
        self.app.hud.show("⌨️ Клавиши обновлены", f"Смена: {sw}  |  Кнопки: {', '.join(new_keys)}", ACCENT)
        self.destroy()

    def _on_close(self):
        self.app.capture_callback = None
        self.destroy()


class ProfileEditorDialog(tk.Toplevel):
    """Edit or create a profile and choose functions for every configured key."""

    def __init__(self, app: "MouseHubApp", profile_idx: int | None = None):
        super().__init__(app.root)
        self.app = app
        self.profile_idx = profile_idx
        self.is_new = profile_idx is None

        if self.is_new:
            self.prof = {
                "id": f"custom_{int(time.time())}",
                "name": "Новый профиль",
                "icon": "🖥️",
                "color": "#60a5fa",
                "passthrough": False,
                "desc": "Пользовательский профиль",
                "bindings": {k: {"action": "none", "label": "— Без действия"} for k in app.action_keys()},
            }
        else:
            self.prof = json.loads(json.dumps(app.cfg["profiles"][profile_idx]))

        self.title("Новый профиль" if self.is_new else f"Редактировать профиль: {self.prof['name']}")
        self.configure(bg=BG)
        self.geometry("760x560")
        self.minsize(700, 500)
        self.transient(app.root)
        self.grab_set()

        # Header
        hdr = tk.Frame(self, bg=CARD, padx=16, pady=12)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text=f"{'➕ Новый профиль' if self.is_new else '✏️ Настройка профиля и функций'}",
            bg=CARD, fg=TEXT, font=("Segoe UI", 12, "bold"),
        ).pack(side="left")

        body = tk.Frame(self, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)

        # Profile meta card
        meta = tk.Frame(body, bg=CARD, padx=14, pady=12)
        meta.pack(fill="x", pady=(0, 12))

        row1 = tk.Frame(meta, bg=CARD)
        row1.pack(fill="x", pady=(0, 8))

        tk.Label(row1, text="Иконка:", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.var_icon = tk.StringVar(value=self.prof.get("icon", "⚡"))
        ttk.Combobox(row1, textvariable=self.var_icon, values=PROFILE_ICONS, width=4).pack(side="left", padx=(6, 12))

        tk.Label(row1, text="Название:", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.var_name = tk.StringVar(value=self.prof.get("name", ""))
        tk.Entry(row1, textvariable=self.var_name, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", width=26, font=("Segoe UI", 10)).pack(side="left", padx=(6, 12), ipady=3)

        tk.Label(row1, text="Цвет:", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        cur_col = self.prof.get("color", "#a78bfa")
        color_names = [c[0] for c in PROFILE_COLORS]
        matched_cname = next((c[0] for c in PROFILE_COLORS if c[1].lower() == cur_col.lower()), color_names[2])
        self.var_color_name = tk.StringVar(value=matched_cname)
        ttk.Combobox(row1, textvariable=self.var_color_name, values=color_names, width=12, state="readonly").pack(side="left", padx=6)

        row2 = tk.Frame(meta, bg=CARD)
        row2.pack(fill="x", pady=(0, 6))
        tk.Label(row2, text="Описание:", bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.var_desc = tk.StringVar(value=self.prof.get("desc", ""))
        tk.Entry(row2, textvariable=self.var_desc, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 9)).pack(side="left", fill="x", expand=True, padx=(6, 0), ipady=3)

        self.var_pass = tk.BooleanVar(value=bool(self.prof.get("passthrough", False)))
        tk.Checkbutton(
            meta,
            text="Игровой режим (passthrough) — не перехватывать кнопки, пропускать их напрямую в игры",
            variable=self.var_pass, bg=CARD, fg=TEXT, selectcolor=BG,
            activebackground=CARD, activeforeground=TEXT, font=("Segoe UI", 9),
            command=self._toggle_passthrough_state,
        ).pack(anchor="w", pady=(4, 0))

        # Bindings section
        tk.Label(body, text="Функции для каждой кнопки:", bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 6))

        self.binds_container = tk.Frame(body, bg=BG)
        self.binds_container.pack(fill="both", expand=True)

        self.rows_ui = {}
        for key_name in app.action_keys():
            b = self.prof.get("bindings", {}).get(key_name, {"action": "none", "label": "— Без действия"})
            self._build_key_row(key_name, b)

        self._toggle_passthrough_state()

        # Footer
        foot = tk.Frame(self, bg=CARD, padx=16, pady=10)
        foot.pack(fill="x")
        if not self.is_new and len(app.cfg["profiles"]) > 1:
            tk.Button(
                foot, text="🗑️ Удалить профиль", bg=BG, fg=RED, activebackground=CARD_ALT,
                relief="flat", padx=12, pady=6, font=("Segoe UI", 9), command=self._delete_profile,
            ).pack(side="left")

        tk.Button(
            foot, text="Отмена", bg=CARD_ALT, fg=TEXT, relief="flat", padx=14, pady=6,
            font=("Segoe UI", 9), command=self.destroy,
        ).pack(side="right", padx=(8, 0))
        tk.Button(
            foot, text="💾 Сохранить профиль", bg=ACCENT, fg=TEXT, activebackground=ACCENT_HOVER,
            relief="flat", padx=16, pady=6, font=("Segoe UI", 9, "bold"), command=self._save,
        ).pack(side="right")

    def _build_key_row(self, key_name: str, binding: dict):
        card = tk.Frame(self.binds_container, bg=CARD, padx=12, pady=10)
        card.pack(fill="x", pady=5)

        top = tk.Frame(card, bg=CARD)
        top.pack(fill="x")

        tk.Label(top, text=key_name, bg=BG, fg=ACCENT2, font=("Consolas", 11, "bold"), width=8, pady=3).pack(side="left", padx=(0, 10))

        act_id = binding.get("action", "none")
        if act_id not in ACTION_BY_ID:
            act_id = "none"
        act_var = tk.StringVar(value=ACTION_BY_ID[act_id][1])
        cb = ttk.Combobox(top, textvariable=act_var, values=ACTION_TITLES, width=42, state="readonly")
        cb.pack(side="left", fill="x", expand=True)

        # Extra row for parameter (shortcut combo or program path)
        param_row = tk.Frame(card, bg=CARD)
        val_var = tk.StringVar(value=binding.get("value", ""))
        lbl_param = tk.Label(param_row, text="", bg=CARD, fg=MUTED, font=("Segoe UI", 9))
        lbl_param.pack(side="left", padx=(74, 6))
        ent_val = tk.Entry(param_row, textvariable=val_var, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Consolas", 9))
        ent_val.pack(side="left", fill="x", expand=True, ipady=3)
        btn_browse = tk.Button(
            param_row, text="Обзор...", bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
            relief="flat", padx=10, pady=2, font=("Segoe UI", 9),
            command=lambda v=val_var: self._browse_exe(v),
        )

        def _update_param(*_args):
            aid = TITLE_TO_ACTION_ID.get(act_var.get(), "none")
            needs_val = ACTION_BY_ID[aid][2]
            if not needs_val:
                param_row.pack_forget()
                return
            param_row.pack(fill="x", pady=(6, 0))
            if aid == "shortcut":
                lbl_param.config(text="Клавиши (напр. ctrl+b, win+shift+s):")
                btn_browse.pack_forget()
                if not val_var.get().strip():
                    val_var.set("ctrl+b")
            elif aid == "launch":
                lbl_param.config(text="Путь к .exe:")
                btn_browse.pack(side="right", padx=(6, 0))
                if not val_var.get().strip():
                    val_var.set(r"C:\Program Files\Everything\Everything.exe")

        cb.bind("<<ComboboxSelected>>", _update_param)
        _update_param()

        self.rows_ui[key_name] = {
            "card": card,
            "cb": cb,
            "act_var": act_var,
            "val_var": val_var,
            "ent_val": ent_val,
            "btn_browse": btn_browse,
            "orig_binding": binding,
        }

    def _browse_exe(self, var: tk.StringVar):
        p = filedialog.askopenfilename(
            parent=self,
            title="Выбери программу для запуска",
            filetypes=[("Программы (*.exe;*.bat;*.lnk)", "*.exe;*.bat;*.lnk"), ("Все файлы", "*.*")],
        )
        if p:
            var.set(os.path.normpath(p))

    def _toggle_passthrough_state(self):
        disabled = self.var_pass.get()
        st = "disabled" if disabled else "readonly"
        ent_st = "disabled" if disabled else "normal"
        for info in self.rows_ui.values():
            info["cb"].configure(state=st)
            info["ent_val"].configure(state=ent_st)
            info["btn_browse"].configure(state=ent_st)

    def _delete_profile(self):
        if len(self.app.cfg["profiles"]) <= 1:
            return
        if messagebox.askyesno(APP_NAME, f"Удалить профиль «{self.prof['name']}»?", parent=self):
            self.app.cfg["profiles"].pop(self.profile_idx)
            self.app.cfg["active_profile_index"] = self.app.cfg["active_profile_index"] % len(self.app.cfg["profiles"])
            save_config(self.app.cfg)
            self.app.refresh_ui()
            self.app.rebuild_tray_menu()
            self.destroy()

    def _save(self):
        name = self.var_name.get().strip() or "Профиль"
        color_hex = next((c[1] for c in PROFILE_COLORS if c[0] == self.var_color_name.get()), "#a78bfa")
        passthrough = self.var_pass.get()

        new_bindings = {}
        for k, info in self.rows_ui.items():
            if passthrough:
                new_bindings[k] = {"action": "none", "label": "Игровой бинд (не перехватывается)"}
                continue
            aid = TITLE_TO_ACTION_ID.get(info["act_var"].get(), "none")
            val = info["val_var"].get().strip()
            if aid == "shortcut" and not parse_combo(val):
                messagebox.showwarning(APP_NAME, f"Кнопка {k}: укажи корректную комбинацию клавиш (например, ctrl+b или alt+f4).", parent=self)
                return
            # Preserve custom label if action & value didn't change
            orig = info["orig_binding"]
            if orig.get("action") == aid and orig.get("value", "") == val and orig.get("label"):
                label = orig["label"]
            else:
                label = default_label_for_action(aid, val)
            entry = {"action": aid, "label": label}
            if ACTION_BY_ID[aid][2]:
                entry["value"] = val
            new_bindings[k] = entry

        updated = {
            "id": self.prof.get("id", f"prof_{int(time.time())}"),
            "name": name,
            "icon": self.var_icon.get().strip() or "⚡",
            "color": color_hex,
            "passthrough": passthrough,
            "desc": self.var_desc.get().strip(),
            "bindings": new_bindings,
        }

        if self.is_new:
            self.app.cfg["profiles"].append(updated)
            self.app.cfg["active_profile_index"] = len(self.app.cfg["profiles"]) - 1
        else:
            self.app.cfg["profiles"][self.profile_idx] = updated

        save_config(self.app.cfg)
        self.app.refresh_ui()
        self.app.rebuild_tray_menu()
        self.app.hud.show(f"{updated['icon']} Сохранено: {updated['name']}", "Новые функции уже активны", updated["color"])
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

        self.root = tk.Tk()
        self.root.title(f"MouseHub v{APP_VERSION} — Профили кнопок мыши")
        self.root.geometry("840x610")
        self.root.minsize(740, 520)
        self.root.configure(bg=BG)
        if ICON_PATH.exists():
            try:
                self.root.iconbitmap(str(ICON_PATH))
            except Exception:
                pass
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.tray = None
        self.hud = FloatingHUD(self.root)
        self.build_ui()
        self.refresh_ui()

        self.start_hook_thread()
        self.start_udp_listener()
        self.start_tray()

        if start_minimized:
            self.root.withdraw()

    def action_keys(self) -> list[str]:
        return self.cfg.get("action_keys", ["F13", "F14", "F15"])

    def active_profile(self) -> dict:
        idx = self.cfg.get("active_profile_index", 0) % len(self.cfg["profiles"])
        return self.cfg["profiles"][idx]

    def build_ui(self):
        hdr = tk.Frame(self.root, bg=CARD, height=60)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        tk.Label(hdr, text="🖱️ MouseHub", bg=CARD, fg=TEXT, font=("Segoe UI", 15, "bold")).pack(side="left", padx=(18, 6))
        tk.Label(hdr, text=f"v{APP_VERSION}", bg=CARD_ALT, fg=ACCENT2, font=("Consolas", 9, "bold"), padx=6, pady=2).pack(side="left", padx=(0, 10))
        self.lbl_active = tk.Label(hdr, text="", bg=CARD, fg=GREEN, font=("Segoe UI", 11, "bold"))
        self.lbl_active.pack(side="left", padx=6)

        tk.Button(
            hdr, text="Свернуть в трей", bg=BG, fg=MUTED, activebackground=CARD_ALT, relief="flat",
            padx=12, pady=5, font=("Segoe UI", 9), command=self.hide_window,
        ).pack(side="right", padx=14, pady=12)

        body = tk.Frame(self.root, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)

        # Controls toolbar
        ctrl = tk.Frame(body, bg=CARD, padx=14, pady=10)
        ctrl.pack(fill="x", pady=(0, 12))

        self.lbl_keys_summary = tk.Label(ctrl, text="", bg=CARD, fg=TEXT, font=("Segoe UI", 10))
        self.lbl_keys_summary.pack(side="left")

        tk.Button(
            ctrl, text="⌨️ Настроить клавиши", bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
            relief="flat", padx=10, pady=5, font=("Segoe UI", 9, "bold"), command=self.open_keys_dialog,
        ).pack(side="left", padx=(12, 6))

        tk.Button(
            ctrl, text="+ Новый профиль", bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
            relief="flat", padx=10, pady=5, font=("Segoe UI", 9), command=lambda: self.open_profile_editor(None),
        ).pack(side="left", padx=4)

        tk.Button(
            ctrl, text="↻ Следующий профиль", bg=ACCENT, fg=TEXT, activebackground=ACCENT_HOVER,
            relief="flat", padx=12, pady=5, font=("Segoe UI", 9, "bold"), command=self.cycle_profile,
        ).pack(side="right", padx=(6, 0))

        tk.Button(
            ctrl, text="🔍 OCR", bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
            relief="flat", padx=10, pady=5, font=("Segoe UI", 9), command=self.trigger_ocr,
        ).pack(side="right", padx=4)

        # Scrollable profiles container
        scroll_wrap = tk.Frame(body, bg=BG)
        scroll_wrap.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(scroll_wrap, bg=BG, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(scroll_wrap, orient="vertical", command=self.canvas.yview)
        self.cards_frame = tk.Frame(self.canvas, bg=BG)
        self.cards_frame.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas_win = self.canvas.create_window((0, 0), window=self.cards_frame, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfig(self.canvas_win, width=e.width))
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"))

        # Footer
        foot = tk.Frame(body, bg=CARD, padx=14, pady=10)
        foot.pack(fill="x", pady=(10, 0))

        self.var_startup = tk.BooleanVar(value=is_startup_enabled())
        tk.Checkbutton(
            foot, text="Запускать MouseHub автоматически при старте Windows (свёрнутым в трей)",
            variable=self.var_startup, bg=CARD, fg=TEXT, selectcolor=BG,
            activebackground=CARD, activeforeground=TEXT, font=("Segoe UI", 10),
            command=self.toggle_startup,
        ).pack(anchor="w")

        tk.Label(
            foot,
            text="Нажми «✏️ Настроить» (или кликни по любой кнопке профиля), чтобы поменять функции — включая перелистывание рабочих столов, OCR, медиаклавиши и свои хоткеи.",
            bg=CARD, fg=MUTED, font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(4, 0))

    def refresh_ui(self):
        prof = self.active_profile()
        self.lbl_active.config(text=f"● {prof['icon']} {prof['name']}", fg=prof.get("color", GREEN))
        sw = self.cfg.get("switch_key", "F16")
        ak = ", ".join(self.action_keys())
        self.lbl_keys_summary.config(text=f"Смена: {sw}   •   Кнопки: {ak}")

        for w in self.cards_frame.winfo_children():
            w.destroy()

        active_idx = self.cfg.get("active_profile_index", 0) % len(self.cfg["profiles"])
        for idx, p in enumerate(self.cfg["profiles"]):
            is_act = idx == active_idx
            border = p.get("color", ACCENT) if is_act else BORDER_DIM
            outer = tk.Frame(self.cards_frame, bg=border, padx=2 if is_act else 1, pady=2 if is_act else 1)
            outer.pack(fill="x", pady=6)

            card_bg = "#201b33" if is_act else CARD
            card = tk.Frame(outer, bg=card_bg, padx=14, pady=10)
            card.pack(fill="x")

            top = tk.Frame(card, bg=card_bg)
            top.pack(fill="x")
            tk.Label(top, text=f"{p['icon']} {p['name']}", bg=card_bg, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(side="left")
            if is_act:
                tk.Label(top, text="АКТИВЕН", bg=p.get("color", ACCENT), fg="#0f0d16", font=("Segoe UI", 8, "bold"), padx=8, pady=2).pack(side="left", padx=10)

            tk.Button(
                top, text="✏️ Настроить", bg=CARD_ALT, fg=TEXT, activebackground=ACCENT, relief="flat",
                padx=10, pady=2, font=("Segoe UI", 9), command=lambda i=idx: self.open_profile_editor(i),
            ).pack(side="right", padx=(6, 0))

            if not is_act:
                tk.Button(
                    top, text="Выбрать", bg=BG, fg=TEXT, activebackground=ACCENT, relief="flat",
                    padx=10, pady=2, font=("Segoe UI", 9), command=lambda i=idx: self.select_profile(i),
                ).pack(side="right")

            if p.get("desc"):
                tk.Label(card, text=p["desc"], bg=card_bg, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 6))

            # Render pills in rows of up to 3 for clean wrapping
            keys = self.action_keys()
            for row_start in range(0, len(keys), 3):
                binds_row = tk.Frame(card, bg=card_bg)
                binds_row.pack(fill="x", pady=(0, 4))
                for k in keys[row_start : row_start + 3]:
                    b = p.get("bindings", {}).get(k, {})
                    pill = tk.Frame(binds_row, bg=BG, padx=10, pady=6, cursor="hand2")
                    pill.pack(side="left", padx=(0, 8), fill="x", expand=True)
                    lbl_k = tk.Label(pill, text=k, bg=BG, fg=p.get("color", ACCENT2), font=("Consolas", 10, "bold"), cursor="hand2")
                    lbl_k.pack(side="left")
                    lbl_t = tk.Label(pill, text="  " + b.get("label", "—"), bg=BG, fg=TEXT, font=("Segoe UI", 9), cursor="hand2")
                    lbl_t.pack(side="left")
                    for w_click in (pill, lbl_k, lbl_t):
                        w_click.bind("<Button-1>", lambda _e, i=idx: self.open_profile_editor(i))

        if self.tray:
            self.tray.title = f"MouseHub — {prof['icon']} {prof['name']}"

    def open_keys_dialog(self):
        KeysDialog(self)

    def open_profile_editor(self, idx: int | None):
        ProfileEditorDialog(self, idx)

    def select_profile(self, idx: int):
        self.cfg["active_profile_index"] = idx % len(self.cfg["profiles"])
        save_config(self.cfg)
        p = self.active_profile()
        keys = self.action_keys()
        sub = "  |  ".join(f"{k}: {p.get('bindings', {}).get(k, {}).get('label', '—')}" for k in keys[:4])
        self.hud.show(f"{p['icon']} Профиль: {p['name']}", sub, p.get("color", ACCENT), duration_ms=2400)
        self.root.after(0, self.refresh_ui)

    def select_profile_by_id(self, prof_id: str):
        for i, p in enumerate(self.cfg["profiles"]):
            if p.get("id") == prof_id:
                self.select_profile(i)
                return

    def start_udp_listener(self):
        """Listens on localhost UDP 18995 for external profile switching (e.g. from scripts)."""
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
        nxt = (self.cfg.get("active_profile_index", 0) + 1) % len(self.cfg["profiles"])
        self.select_profile(nxt)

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
                self.hud.show("Ошибка OCR", str(e)[:60], RED)

        self.root.after(0, _open)

    def _run_ocr_worker(self, cropped_img):
        try:
            text = recognize_pil_image(cropped_img)
            if text.strip():
                copy_to_clipboard(text)
                one_line = " ".join(text.split())
                preview = one_line[:65] + ("…" if len(one_line) > 65 else "")
                self.hud.show(f"✅ OCR скопирован ({len(text)} симв.)", preview, GREEN, duration_ms=2600)
            else:
                self.hud.show("OCR: текст не найден", "Попробуй выделить область чуть крупнее", AMBER, duration_ms=2000)
        except Exception as e:
            self.hud.show("Ошибка OCR", str(e)[:70], RED, duration_ms=2500)

    def execute_binding(self, key_name: str):
        p = self.active_profile()
        if p.get("passthrough", False):
            return
        b = p.get("bindings", {}).get(key_name, {})
        act = b.get("action", "none")

        if act == "ocr":
            self.trigger_ocr()
        elif act == "topmost":
            state, title = toggle_active_window_topmost()
            if state == "pinned":
                self.hud.show("📌 Закреплено поверх окон", title, GREEN, duration_ms=1900)
            elif state == "unpinned":
                self.hud.show("📍 Откреплено", title, MUTED, duration_ms=1600)
            else:
                self.hud.show("⚠ Не удалось закрепить", title, AMBER, duration_ms=2200)
        elif act == "desktop_cycle":
            title, sub = switch_virtual_desktop("cycle")
            self.hud.show(title, sub, BLUE, duration_ms=1400)
        elif act == "desktop_next":
            title, sub = switch_virtual_desktop("next")
            self.hud.show(title, sub, BLUE, duration_ms=1400)
        elif act == "desktop_prev":
            title, sub = switch_virtual_desktop("prev")
            self.hud.show(title, sub, BLUE, duration_ms=1400)
        elif act == "task_view":
            send_vks([VK_MAP["Win"], VK_MAP["Tab"]])
            self.hud.show("🗂️ Обзор рабочих столов", "Win + Tab", BLUE, duration_ms=1100)
        elif act == "minimize_all":
            send_vks([VK_MAP["Win"], VK_MAP["D"]])
            self.hud.show("🪟 Рабочий стол (Win+D)", "", BLUE, duration_ms=1100)
        elif act == "fix_taskbar":
            title, sub = fix_windows_taskbar()
            self.hud.show(title, sub, GREEN, duration_ms=1600)
        elif act == "media_play_pause":
            send_vks([VK_MAP["MediaPlayPause"]], pre_delay=0.01)
            self.hud.show("⏯️ Пауза / Плей", "", ACCENT2, duration_ms=900)
        elif act == "media_next":
            send_vks([VK_MAP["MediaNext"]], pre_delay=0.01)
            self.hud.show("⏭️ Следующий трек", "", ACCENT2, duration_ms=900)
        elif act == "media_prev":
            send_vks([VK_MAP["MediaPrev"]], pre_delay=0.01)
            self.hud.show("⏮️ Предыдущий трек", "", ACCENT2, duration_ms=900)
        elif act == "volume_mute":
            send_vks([VK_MAP["VolumeMute"]], pre_delay=0.01)
            self.hud.show("🔇 Звук переключён", "", ACCENT2, duration_ms=900)
        elif act == "shortcut":
            val = b.get("value", "")
            send_combo(val)
            self.hud.show(f"{p['icon']} {b.get('label', val)}", "", p.get("color", AMBER), duration_ms=950)
        elif act == "launch":
            val = b.get("value", "")
            if val and os.path.exists(val):
                subprocess.Popen([val])
                self.hud.show(f"▶ {b.get('label', 'Запуск')}", "", BLUE, duration_ms=1300)
            else:
                self.hud.show("Программа не найдена", f"Измени путь в настройке профиля: {val}", RED, duration_ms=2500)

    def start_hook_thread(self):
        def _hook_loop():
            self.hook_thread_id = kernel32.GetCurrentThreadId()

            def low_level_proc(nCode, wParam, lParam):
                if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if not (kb.flags & LLKHF_INJECTED):
                        vk = kb.vkCode

                        # Live key-capture mode from KeysDialog
                        cb = self.capture_callback
                        if cb is not None:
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
                            for kn in self.action_keys():
                                kvk = resolve_vk(kn)
                                if kvk and vk == kvk:
                                    act = prof.get("bindings", {}).get(kn, {}).get("action", "none")
                                    if act == "none":
                                        break  # don't swallow unbound keys
                                    if now - self.last_press.get(vk, 0) > 0.18:
                                        self.last_press[vk] = now
                                        threading.Thread(target=self.execute_binding, args=(kn,), daemon=True).start()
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
            return lambda _icon, _item: self.select_profile(profile_index)

        items = [
            pystray.MenuItem("Открыть MouseHub", self.show_window, default=True),
            pystray.MenuItem("↻ Следующий профиль", lambda _i, _it: self.cycle_profile()),
            pystray.Menu.SEPARATOR,
        ]
        for idx, p in enumerate(self.cfg["profiles"]):
            items.append(
                pystray.MenuItem(
                    f"{p.get('icon', '⚡')} Профиль: {p.get('name', f'#{idx + 1}')}",
                    _make_select(idx),
                )
            )
        items.extend([
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🔄 Перелистнуть рабочий стол", lambda _i, _it: self.hud.show(*switch_virtual_desktop("cycle"), BLUE, 1400)),
            pystray.MenuItem("🔍 OCR-скриншот сейчас", lambda _i, _it: self.trigger_ocr()),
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
