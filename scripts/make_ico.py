#!/usr/bin/env python3
"""Build data/icons/folio.ico from a small procedural raster (no ImageMagick needed)."""
from __future__ import annotations

import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "icons", "folio.ico")


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _rr_alpha(px: float, py: float, size: int) -> int:
    rad = size * 0.20
    inset = size * 0.0625
    ix = min(max(px, inset + rad), size - inset - rad)
    iy = min(max(py, inset + rad), size - inset - rad)
    d = ((px - ix) ** 2 + (py - iy) ** 2) ** 0.5 - rad
    if d <= -0.5:
        return 255
    if d >= 0.5:
        return 0
    return int(255 * (0.5 - d))


def make_png(size: int) -> bytes:
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        t = y / max(1, size - 1)
        br = int(0xFF * (1 - t) + 0xD9 * t)
        bg = int(0x7B * (1 - t) + 0x30 * t)
        bb = int(0x63 * (1 - t) + 0x4F * t)
        for x in range(size):
            xx, yy = x + 0.5, y + 0.5
            a = _rr_alpha(xx, yy, size)
            pr, pg, pb = br, bg, bb
            left, right = size * 0.30, size * 0.70
            top, bottom = size * 0.19, size * 0.81
            fold = size * 0.17
            if left <= xx <= right and top <= yy <= bottom:
                if xx > right - fold and yy < top + fold and (xx - (right - fold)) + (yy - top) < fold:
                    pr, pg, pb = 0xF1, 0xC5, 0xCC
                else:
                    pr, pg, pb = 255, 255, 255
                for ly, op in ((0.48, 0.85), (0.59, 0.45), (0.70, 0.25)):
                    ly0 = size * ly
                    lx0 = size * 0.34
                    lx1 = size * (0.34 + 0.31 * (0.65 if ly > 0.65 else 1))
                    if abs(yy - ly0) < size * 0.023 and lx0 <= xx <= lx1:
                        pr = int(0xD9 * op + 255 * (1 - op))
                        pg = int(0x30 * op + 255 * (1 - op))
                        pb = int(0x4F * op + 255 * (1 - op))
            raw += bytes((pr, pg, pb, a))
    compressed = zlib.compress(bytes(raw), 9)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def main() -> None:
    sizes = [16, 32, 48, 256]
    pngs = [make_png(s) for s in sizes]
    n = len(sizes)
    offset = 6 + 16 * n
    entries = bytearray()
    data = bytearray()
    for s, png in zip(sizes, pngs):
        w = 0 if s >= 256 else s
        h = 0 if s >= 256 else s
        entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    ico = struct.pack("<HHH", 0, 1, n) + entries + data
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "wb") as f:
        f.write(ico)
    print(f"wrote {OUT} ({len(ico)} bytes)")


if __name__ == "__main__":
    main()
