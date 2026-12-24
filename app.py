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
from tkinter import messagebox, ttk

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
APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
ICON_PATH = APP_DIR / "mousehub.ico"

BG = "#12101a"
CARD = "#1b1828"
CARD_ALT = "#241f36"
ACCENT = "#8b5cf6"
ACCENT2 = "#a78bfa"
TEXT = "#f3f0ff"
MUTED = "#a69ec4"
GREEN = "#34d399"
AMBER = "#fbbf24"
BLUE = "#60a5fa"

_MUTEX_HANDLE = None


def ensure_single_instance() -> bool:
    global _MUTEX_HANDLE
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _MUTEX_HANDLE = k32.CreateMutexW(None, False, f"Local\\{APP_NAME}_SingleInstance_Mutex")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False
    return True


# Virtual key map (F1..F24)
VK_MAP = {f"F{i}": 0x70 + (i - 1) for i in range(1, 25)}
VK_CTRL = 0x11
VK_SHIFT = 0x10
VK_ALT = 0x12
VK_BACK = 0x08
VK_DEL = 0x2E
VK_B = 0x42
VK_Z = 0x5A
VK_K = 0x4B
VK_L = 0x4C
VK_J = 0x4A

SHORTCUT_TABLE = {
    "ctrl+b": [VK_CTRL, VK_B],
    "shift+backspace": [VK_SHIFT, VK_BACK],
    "ctrl+z": [VK_CTRL, VK_Z],
    "ctrl+shift+z": [VK_CTRL, VK_SHIFT, VK_Z],
    "k": [VK_K],
    "l": [VK_L],
    "j": [VK_J],
    "delete": [VK_DEL],
}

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

# Win32 SendInput structs
INPUT_KEYBOARD = 1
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


def send_combo(combo_name: str):
    keys = SHORTCUT_TABLE.get(combo_name.lower(), [])
    if not keys:
        return
    events = []
    for vk in keys:
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.u.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=None)
        events.append(inp)
    for vk in reversed(keys):
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.u.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=None)
        events.append(inp)
    arr = (INPUT * len(events))(*events)
    user32.SendInput(len(events), ctypes.byref(arr), ctypes.sizeof(INPUT))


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


def default_config() -> dict:
    return {
        "switch_key": "F16",
        "active_profile_index": 0,
        "profiles": [
            {
                "id": "games",
                "name": "Игры",
                "icon": "🎮",
                "color": "#34d399",
                "passthrough": True,
                "desc": "Пустой профиль — F13/F14/F15 работают как твои обычные игровые бинды",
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
                "desc": "OCR-скриншот текста, закрепление окон поверх всех и мгновенный поиск",
                "bindings": {
                    "F13": {"action": "ocr", "label": "🔍 OCR-скриншот текста → буфер"},
                    "F14": {"action": "topmost", "label": "📌 Закрепить окно поверх всех"},
                    "F15": {"action": "launch", "value": r"C:\Program Files\Everything\Everything.exe", "label": "🔎 Открыть Everything"},
                },
            },
        ],
    }


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            if "profiles" in d and "switch_key" in d:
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
            vbs = APP_DIR / "MouseHub.vbs"
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, f'wscript.exe "{vbs}" --minimized')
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


class MouseHubApp:
    def __init__(self, start_minimized: bool = False):
        self.cfg = load_config()
        self.icon_img = create_tray_icon()
        self.hook_id = None
        self.hook_proc = None
        self.hook_thread_id = None
        self.snipper_open = False
        self.last_press = {}

        self.root = tk.Tk()
        self.root.title("MouseHub — Профили кнопок мыши")
        self.root.geometry("760x540")
        self.root.minsize(700, 480)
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

    def active_profile(self) -> dict:
        idx = self.cfg.get("active_profile_index", 0) % len(self.cfg["profiles"])
        return self.cfg["profiles"][idx]

    def build_ui(self):
        hdr = tk.Frame(self.root, bg=CARD, height=60)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        tk.Label(hdr, text="🖱️ MouseHub", bg=CARD, fg=TEXT, font=("Segoe UI", 15, "bold")).pack(side="left", padx=18)
        self.lbl_active = tk.Label(hdr, text="", bg=CARD, fg=GREEN, font=("Segoe UI", 11, "bold"))
        self.lbl_active.pack(side="left", padx=10)

        tk.Button(
            hdr, text="Свернуть в трей", bg=BG, fg=MUTED, activebackground=CARD_ALT, relief="flat",
            padx=12, pady=5, font=("Segoe UI", 9), command=self.hide_window
        ).pack(side="right", padx=14, pady=12)

        body = tk.Frame(self.root, bg=BG, padx=16, pady=12)
        body.pack(fill="both", expand=True)

        ctrl = tk.Frame(body, bg=CARD, padx=14, pady=10)
        ctrl.pack(fill="x", pady=(0, 12))

        tk.Label(ctrl, text="Клавиша переключения профиля:", bg=CARD, fg=TEXT, font=("Segoe UI", 10)).pack(side="left")
        self.var_sw = tk.StringVar(value=self.cfg.get("switch_key", "F16"))
        sw_cb = ttk.Combobox(ctrl, textvariable=self.var_sw, values=[f"F{i}" for i in range(13, 25)], width=6, state="readonly")
        sw_cb.pack(side="left", padx=8)
        sw_cb.bind("<<ComboboxSelected>>", self.on_switch_key_changed)

        tk.Button(
            ctrl, text="↻ Следующий профиль", bg=ACCENT, fg=TEXT, activebackground="#7c3aed",
            relief="flat", padx=12, pady=5, font=("Segoe UI", 9, "bold"), command=self.cycle_profile
        ).pack(side="left", padx=8)

        tk.Button(
            ctrl, text="🔍 Тест OCR", bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
            relief="flat", padx=10, pady=5, font=("Segoe UI", 9), command=self.trigger_ocr
        ).pack(side="right", padx=4)

        self.cards_frame = tk.Frame(body, bg=BG)
        self.cards_frame.pack(fill="both", expand=True)

        foot = tk.Frame(body, bg=CARD, padx=14, pady=10)
        foot.pack(fill="x", pady=(10, 0))

        self.var_startup = tk.BooleanVar(value=is_startup_enabled())
        tk.Checkbutton(
            foot, text="Запускать MouseHub автоматически при старте Windows (свёрнутым в трей)",
            variable=self.var_startup, bg=CARD, fg=TEXT, selectcolor=BG,
            activebackground=CARD, activeforeground=TEXT, font=("Segoe UI", 10),
            command=self.toggle_startup
        ).pack(anchor="w")

        tk.Label(
            foot,
            text="Совет для софта мыши (G HUB / Razer / др.): назначь F16 на кнопку смены профиля, а F13, F14, F15 — на 3 доп. кнопки.",
            bg=CARD, fg=MUTED, font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(4, 0))

    def refresh_ui(self):
        prof = self.active_profile()
        self.lbl_active.config(text=f"● Активен: {prof['icon']} {prof['name']}", fg=prof.get("color", GREEN))

        for w in self.cards_frame.winfo_children():
            w.destroy()

        active_idx = self.cfg.get("active_profile_index", 0) % len(self.cfg["profiles"])
        for idx, p in enumerate(self.cfg["profiles"]):
            is_act = idx == active_idx
            border = p.get("color", ACCENT) if is_act else "#2a243f"
            outer = tk.Frame(self.cards_frame, bg=border, padx=2 if is_act else 1, pady=2 if is_act else 1)
            outer.pack(fill="x", pady=6)

            card = tk.Frame(outer, bg=CARD if not is_act else "#201b33", padx=14, pady=10)
            card.pack(fill="x")

            top = tk.Frame(card, bg=card["bg"])
            top.pack(fill="x")
            tk.Label(top, text=f"{p['icon']} {p['name']}", bg=card["bg"], fg=TEXT, font=("Segoe UI", 12, "bold")).pack(side="left")
            if is_act:
                tk.Label(top, text="АКТИВЕН", bg=p.get("color", ACCENT), fg="#0f0d16", font=("Segoe UI", 8, "bold"), padx=8, pady=2).pack(side="left", padx=10)
            else:
                tk.Button(
                    top, text="Выбрать", bg=CARD_ALT, fg=TEXT, relief="flat", padx=10, pady=2,
                    font=("Segoe UI", 9), command=lambda i=idx: self.select_profile(i)
                ).pack(side="right")

            tk.Label(card, text=p.get("desc", ""), bg=card["bg"], fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 6))

            binds_row = tk.Frame(card, bg=card["bg"])
            binds_row.pack(fill="x")
            for k in ("F13", "F14", "F15"):
                b = p.get("bindings", {}).get(k, {})
                pill = tk.Frame(binds_row, bg=BG, padx=10, pady=5)
                pill.pack(side="left", padx=(0, 8), fill="x", expand=True)
                tk.Label(pill, text=k, bg=BG, fg=p.get("color", ACCENT2), font=("Consolas", 10, "bold")).pack(side="left")
                tk.Label(pill, text="  " + b.get("label", "—"), bg=BG, fg=TEXT, font=("Segoe UI", 9)).pack(side="left")

        if self.tray:
            self.tray.title = f"MouseHub — {prof['icon']} {prof['name']}"

    def on_switch_key_changed(self, _e=None):
        self.cfg["switch_key"] = self.var_sw.get()
        save_config(self.cfg)
        self.hud.show(f"Клавиша смены профиля: {self.cfg['switch_key']}", "Готово к работе", ACCENT)

    def select_profile(self, idx: int):
        self.cfg["active_profile_index"] = idx % len(self.cfg["profiles"])
        save_config(self.cfg)
        p = self.active_profile()
        sub = "  |  ".join(f"{k}: {p['bindings'][k]['label']}" for k in ("F13", "F14", "F15"))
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
                self.hud.show("Ошибка OCR", str(e)[:60], "#f87171")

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
            self.hud.show("Ошибка OCR", str(e)[:70], "#f87171", duration_ms=2500)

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
                self.hud.show("Программа не найдена", f"Путь можно изменить в config.json: {val}", "#f87171", duration_ms=2500)

    def start_hook_thread(self):
        def _hook_loop():
            self.hook_thread_id = kernel32.GetCurrentThreadId()

            def low_level_proc(nCode, wParam, lParam):
                if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if not (kb.flags & LLKHF_INJECTED):
                        vk = kb.vkCode
                        sw_vk = VK_MAP.get(self.cfg.get("switch_key", "F16"), 0x7F)
                        now = time.monotonic()

                        if vk == sw_vk:
                            if now - self.last_press.get(vk, 0) > 0.22:
                                self.last_press[vk] = now
                                threading.Thread(target=self.cycle_profile, daemon=True).start()
                            return 1

                        prof = self.active_profile()
                        if not prof.get("passthrough", False):
                            for kn in ("F13", "F14", "F15"):
                                if vk == VK_MAP[kn]:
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

    def start_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("Открыть MouseHub", self.show_window, default=True),
            pystray.MenuItem("↻ Следующий профиль", lambda _i, _it: self.cycle_profile()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🎮 Профиль: Игры", lambda _i, _it: self.select_profile(0)),
            pystray.MenuItem("🎬 Профиль: Монтаж (DaVinci)", lambda _i, _it: self.select_profile(1)),
            pystray.MenuItem("⚡ Профиль: QoL", lambda _i, _it: self.select_profile(2)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🔍 OCR-скриншот сейчас", lambda _i, _it: self.trigger_ocr()),
            pystray.MenuItem("Выход", self.quit_app),
        )
        self.tray = pystray.Icon(APP_NAME, self.icon_img, "MouseHub", menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if not ensure_single_instance():
        sys.exit(0)
    minimized = "--minimized" in sys.argv
    MouseHubApp(start_minimized=minimized).run()
