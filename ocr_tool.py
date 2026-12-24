import asyncio
import io
import tkinter as tk
from PIL import Image, ImageEnhance, ImageTk
import mss

import winrt.windows.globalization as wglob
import winrt.windows.graphics.imaging as wimg
import winrt.windows.media.ocr as wocr
import winrt.windows.storage.streams as wstreams


async def _recognize_pil_async(pil_img: Image.Image) -> str:
    w, h = pil_img.size
    if w < 10 or h < 10:
        return ""
    if min(w, h) < 240:
        scale = 2 if min(w, h) >= 80 else 3
        pil_img = pil_img.resize((w * scale, h * scale), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    pil_img.convert("RGB").save(buf, format="PNG")
    raw = buf.getvalue()

    stream = wstreams.InMemoryRandomAccessStream()
    writer = wstreams.DataWriter(stream)
    writer.write_bytes(raw)
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)

    decoder = await wimg.BitmapDecoder.create_async(stream)
    soft_bmp = await decoder.get_software_bitmap_async()

    langs = [l.language_tag for l in wocr.OcrEngine.available_recognizer_languages]
    order = []
    for pref in ("ru", "ru-RU", "en-US", "en"):
        for lt in langs:
            if lt.lower() == pref.lower() and lt not in order:
                order.append(lt)
    if not order and langs:
        order = [langs[0]]

    for lt in order:
        engine = wocr.OcrEngine.try_create_from_language(wglob.Language(lt))
        if not engine:
            continue
        res = await engine.recognize_async(soft_bmp)
        lines = [line.text.strip() for line in res.lines if line.text.strip()]
        if lines:
            return "\n".join(lines)
    return ""


def recognize_pil_image(pil_img: Image.Image) -> str:
    return asyncio.run(_recognize_pil_async(pil_img))


def grab_virtual_desktop() -> tuple[Image.Image, dict]:
    with mss.mss() as sct:
        mon = sct.monitors[0]  # Full virtual desktop across all monitors (handles negative X)
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        return img, dict(mon)


class ScreenSnipper(tk.Toplevel):
    """Freeze-frame multi-monitor snipping selector for OCR."""

    def __init__(self, parent, on_crop):
        super().__init__(parent)
        self.on_crop = on_crop
        self.full_img, self.mon = grab_virtual_desktop()
        self.dim_img = ImageEnhance.Brightness(self.full_img).enhance(0.42)

        self.overrideredirect(True)
        self.attributes("-topmost", True)
        w, h = self.mon["width"], self.mon["height"]
        left, top = self.mon["left"], self.mon["top"]
        self.geometry(f"{w}x{h}+{left}+{top}")
        self.configure(cursor="crosshair")

        self.canvas = tk.Canvas(self, width=w, height=h, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self.tk_dim = ImageTk.PhotoImage(self.dim_img)
        self.canvas.create_image(0, 0, anchor="nw", image=self.tk_dim)

        # Instruction banner centered on primary screen
        px = -left + (self.winfo_screenwidth() // 2)
        py = -top + 38
        self.canvas.create_rectangle(px - 260, py - 18, px + 260, py + 18, fill="#171422", outline="#8b5cf6", width=2)
        self.canvas.create_text(
            px, py,
            text="Выдели область с текстом для OCR  •  ПКМ или Esc — отмена",
            fill="#f3f0ff", font=("Segoe UI", 11, "bold"),
        )

        self.start_x = 0
        self.start_y = 0
        self.rect_id = None
        self.bright_id = None
        self.tk_bright = None

        self.canvas.bind("<ButtonPress-1>", self._on_down)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_up)
        self.canvas.bind("<ButtonPress-3>", lambda _e: self._cancel())
        self.bind("<Escape>", lambda _e: self._cancel())

        self.lift()
        self.focus_force()

    def _on_down(self, event):
        self.start_x = event.x
        self.start_y = event.y
        if self.rect_id:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(
            self.start_x, self.start_y, self.start_x, self.start_y,
            outline="#a78bfa", width=2
        )

    def _on_drag(self, event):
        x1, y1 = min(self.start_x, event.x), min(self.start_y, event.y)
        x2, y2 = max(self.start_x, event.x), max(self.start_y, event.y)
        if x2 - x1 > 4 and y2 - y1 > 4:
            crop = self.full_img.crop((x1, y1, x2, y2))
            self.tk_bright = ImageTk.PhotoImage(crop)
            if self.bright_id:
                self.canvas.delete(self.bright_id)
            self.bright_id = self.canvas.create_image(x1, y1, anchor="nw", image=self.tk_bright)
        if self.rect_id:
            self.canvas.coords(self.rect_id, x1, y1, x2, y2)
            self.canvas.tag_raise(self.rect_id)

    def _on_up(self, event):
        x1, y1 = min(self.start_x, event.x), min(self.start_y, event.y)
        x2, y2 = max(self.start_x, event.x), max(self.start_y, event.y)
        self.destroy()
        if x2 - x1 >= 8 and y2 - y1 >= 8:
            cropped = self.full_img.crop((x1, y1, x2, y2))
            self.on_crop(cropped)
        else:
            self.on_crop(None)

    def _cancel(self):
        self.destroy()
        self.on_crop(None)
