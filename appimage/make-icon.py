#!/usr/bin/env python3
"""Generate a simple 256x256 PNG icon (stdlib only): phone + signal arcs."""
import struct
import sys
import zlib

W = H = 256


def pixel(x: int, y: int) -> tuple[int, int, int, int]:
    # Background: deep blue with slight vertical gradient.
    r, g, b = 18, 64 + y // 6, 140
    # Phone body: white rounded-ish rectangle in the center.
    if 88 <= x <= 168 and 36 <= y <= 220:
        r, g, b = 245, 248, 252
    if 98 <= x <= 158 and 56 <= y <= 196:
        r, g, b = 30, 120, 200
    # Signal arcs above the phone screen (concentric rings, upper half).
    cx, cy = 128, 150
    dist2 = (x - cx) ** 2 + (y - cy) ** 2
    if y < cy:
        for radius in (26, 44, 62):
            if abs(dist2 - radius * radius) < 260:
                r, g, b = 255, 255, 255
    if dist2 < 64:
        r, g, b = 255, 255, 255
    # Home bar.
    if 112 <= x <= 144 and 204 <= y <= 210:
        r, g, b = 120, 140, 160
    return r, g, b, 255


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else "share-iphone.png"
    raw = bytearray()
    for y in range(H):
        raw.append(0)
        for x in range(W):
            raw.extend(pixel(x, y))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    with open(out, "wb") as fh:
        fh.write(png)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
