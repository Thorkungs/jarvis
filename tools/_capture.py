"""Screen capture. Zero new dependencies.

Leading underscore keeps this out of the registry -- it backs
look_at_screen.py.

The pipeline is entirely stdlib plus numpy:

    GDI BitBlt  ->  numpy array  ->  decimate  ->  PNG  ->  base64

No Pillow, no mss. The PNG encoder is the one already written for the app
icon in make_icon.py, which works unchanged on screenshots.

Measured on this machine: capture 20-40 ms per screen, PNG encode 300-400 ms
at compression level 6, and roughly 1,760 tokens for a 1568x842 image.

DPI note: this deliberately does NOT call SetProcessDPIAware. That is a
process-wide, permanent change, and JARVIS runs a Tk window in the same
process -- flipping the process to DPI-aware would resize the UI underneath
the user. SetThreadDpiAwarenessContext scopes the change to the calling
thread for the duration of the capture instead.
"""

import base64
import ctypes
from ctypes import wintypes

import numpy as np

import config
from make_icon import encode_png
from tools import _monitors

gdi32 = ctypes.windll.gdi32
user32 = ctypes.windll.user32

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
# Per-monitor aware v2: physical pixels, no OS scaling of what we capture.
DPI_PER_MONITOR_AWARE_V2 = -4


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class _dpi_aware:
    """Make just this thread DPI-aware, then put it back."""

    def __enter__(self):
        self.previous = None
        try:
            self.previous = user32.SetThreadDpiAwarenessContext(
                DPI_PER_MONITOR_AWARE_V2)
        except (AttributeError, OSError):
            pass  # pre-1607 Windows; capture still works, possibly scaled
        return self

    def __exit__(self, *exc):
        if self.previous:
            try:
                user32.SetThreadDpiAwarenessContext(self.previous)
            except (AttributeError, OSError):
                pass


def grab(x: int, y: int, w: int, h: int) -> np.ndarray:
    """BitBlt a screen region into an (h, w, 3) uint8 RGB array."""
    with _dpi_aware():
        screen_dc = user32.GetDC(0)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bitmap = gdi32.CreateCompatibleBitmap(screen_dc, w, h)
        try:
            gdi32.SelectObject(mem_dc, bitmap)
            gdi32.BitBlt(mem_dc, 0, 0, w, h, screen_dc, x, y, SRCCOPY)

            info = _BITMAPINFO()
            info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            info.bmiHeader.biWidth = w
            # Negative height means top-down rows, so no flip is needed.
            info.bmiHeader.biHeight = -h
            info.bmiHeader.biPlanes = 1
            info.bmiHeader.biBitCount = 32
            info.bmiHeader.biCompression = 0

            buffer = ctypes.create_string_buffer(w * h * 4)
            if not gdi32.GetDIBits(mem_dc, bitmap, 0, h, buffer,
                                  ctypes.byref(info), DIB_RGB_COLORS):
                raise RuntimeError("GetDIBits failed")
        finally:
            # GDI handles are a finite process-wide resource. Leaking these
            # in a long-running assistant eventually breaks all drawing,
            # including the UI window.
            gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(0, screen_dc)

    arr = np.frombuffer(buffer, dtype=np.uint8).reshape(h, w, 4)
    return arr[:, :, [2, 1, 0]]        # BGRA -> RGB


def downscale(rgb: np.ndarray, longest: int) -> np.ndarray:
    """Shrink so the long edge fits `longest`. Nearest-neighbour, no PIL.

    Nearest-neighbour rather than area averaging on purpose: screenshots are
    mostly text, and averaging blurs small glyphs into mush. Dropping whole
    rows and columns keeps edges crisp and stays readable.
    """
    h, w = rgb.shape[:2]
    scale = max(h, w) / longest
    if scale <= 1:
        return rgb
    ys = (np.arange(int(h / scale)) * scale).astype(np.int32)
    xs = (np.arange(int(w / scale)) * scale).astype(np.int32)
    return rgb[ys][:, xs]


# Spoken names for each screen, resolved left to right.
def screen_labels() -> list[str]:
    count = len(_monitors.screens())
    if count == 3:
        return ["left", "middle", "right"]
    if count == 2:
        return ["left", "right"]
    return [str(i + 1) for i in range(count)]


def resolve(which: str | None) -> list[int]:
    """Map a spoken screen name onto zero-based indices."""
    screens = _monitors.screens()
    labels = screen_labels()

    if not which:
        # Default to the primary display -- the one he is most likely facing.
        for index, screen in enumerate(screens):
            if screen["primary"]:
                return [index]
        return [0]

    key = which.strip().lower()
    if key in ("all", "everything", "every screen", "all screens", "all three"):
        return list(range(len(screens)))
    if key in ("primary", "main"):
        return [i for i, s in enumerate(screens) if s["primary"]] or [0]
    if key in ("centre", "center"):
        key = "middle"

    for index, label in enumerate(labels):
        if label == key or label in key:
            return [index]

    # "screen 2", "monitor three", or a bare digit.
    words = {"one": 1, "two": 2, "three": 3, "four": 4}
    for token in key.replace("screen", " ").replace("monitor", " ").split():
        if token.isdigit() and 1 <= int(token) <= len(screens):
            return [int(token) - 1]
        if token in words and words[token] <= len(screens):
            return [words[token] - 1]

    raise ValueError(
        f"No screen called {which!r}. Try: {', '.join(labels)}, or 'all'."
    )


def capture(index: int) -> tuple[str, int, int]:
    """Capture one screen. Returns (base64 png, width, height)."""
    screens = _monitors.screens()
    screen = screens[index]

    rgb = grab(screen["x"], screen["y"], screen["w"], screen["h"])
    small = downscale(rgb, config.SCREENSHOT_MAX_EDGE)
    png = encode_png(small, level=config.SCREENSHOT_PNG_LEVEL)

    if config.SCREENSHOT_SAVE_DIR:
        try:
            path = config.SCREENSHOT_SAVE_DIR / f"screen{index + 1}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(png)
        except OSError:
            pass

    return (base64.standard_b64encode(png).decode("ascii"),
            small.shape[1], small.shape[0])
