"""Generate jarvis.ico -- a blue arc reactor, drawn from scratch.

No Pillow. numpy renders the pixels, zlib compresses them into a PNG, and the
PNG gets wrapped in an ICO container. Windows Vista and later accept PNG data
inside .ico directly, so no BMP/DIB encoding is needed.

Run once:  python make_icon.py
"""

import struct
import zlib
from pathlib import Path

import numpy as np

SIZE = 256
BG = (5, 8, 14)
CYAN = (34, 211, 238)
BLUE = (59, 130, 246)
WHITE = (225, 250, 255)


def render() -> np.ndarray:
    """Return an (SIZE, SIZE, 4) uint8 RGBA image."""
    ax = np.linspace(-1.0, 1.0, SIZE)
    x, y = np.meshgrid(ax, ax)
    dist = np.sqrt(x * x + y * y)
    theta = np.arctan2(y, x)

    rgb = np.zeros((SIZE, SIZE, 3), dtype=np.float64)

    def add(mask, colour, strength=1.0):
        for i in range(3):
            rgb[..., i] += mask * colour[i] * strength

    # Soft outer halo, falling off toward the rim.
    add(np.clip(1.0 - dist / 0.95, 0, 1) ** 3 * 0.55, BLUE)

    # Main ring: a gaussian band at r=0.62 reads as a soft glowing circle.
    add(np.exp(-((dist - 0.62) ** 2) / 0.0035), CYAN, 0.95)

    # Inner ring.
    add(np.exp(-((dist - 0.40) ** 2) / 0.0016), CYAN, 0.7)

    # Twelve radial spokes, gated to the annulus between the two rings.
    spokes = np.cos(theta * 12) ** 24
    band = ((dist > 0.42) & (dist < 0.60)).astype(float)
    add(spokes * band, CYAN, 0.85)

    # Hot core.
    add(np.exp(-(dist ** 2) / 0.02), WHITE, 1.0)
    add(np.exp(-(dist ** 2) / 0.06), CYAN, 0.6)

    # Composite over the dark background, then clip.
    inside = dist <= 1.0
    for i in range(3):
        rgb[..., i] += BG[i] * inside
    rgb = np.clip(rgb, 0, 255)

    # Antialiased circular alpha so the icon is round, not a square tile.
    alpha = np.clip((1.0 - dist) * SIZE / 3.0, 0, 1) * 255

    return np.dstack([rgb, alpha]).astype(np.uint8)


def encode_png(image: np.ndarray, level: int = 9) -> bytes:
    """Minimal PNG encoder. Accepts RGB (h,w,3) or RGBA (h,w,4).

    `level` is the zlib compression level. 9 is right for a 256x256 icon
    written once; screenshots are 1568px wide and encoded on demand, where
    level 9 costs about a second and level 6 is roughly three times faster
    for a few percent more bytes.
    """
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(
            ">I", zlib.crc32(body) & 0xFFFFFFFF)

    h, w = image.shape[:2]
    channels = image.shape[2] if image.ndim == 3 else 1
    colour_type = {3: 2, 4: 6}[channels]   # 2 = truecolour, 6 = truecolour+alpha

    # Each scanline is prefixed with a filter-type byte; 0 means "none".
    raw = b"".join(b"\x00" + image[row].tobytes() for row in range(h))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, colour_type, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, level))
        + chunk(b"IEND", b"")
    )


def encode_ico(png: bytes) -> bytes:
    """Wrap a single PNG in an ICO container.

    Width/height of 0 in the directory entry means 256 -- the field is one
    byte, so 256 does not fit and 0 is the agreed sentinel.
    """
    header = struct.pack("<HHH", 0, 1, 1)                  # reserved, type=icon, count
    entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32,    # w, h, colours, rsvd, planes, bpp
                        len(png), 6 + 16)                  # size, offset past both headers
    return header + entry + png


if __name__ == "__main__":
    out = Path(__file__).parent / "jarvis.ico"
    out.write_bytes(encode_ico(encode_png(render())))
    print(f"wrote {out}  ({out.stat().st_size:,} bytes)")
