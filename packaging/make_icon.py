"""Generate the installer icon (placeholder mark) as a PNG, no dependencies.

Pure zlib/struct PNG writer so CI never needs Pillow. The mark is deliberately
plain (indigo field, white V strokes): honest placeholder art until real
branding exists — nothing here claims to be a finished identity.

Usage: make_icon.py <output.png> [size]
"""

from __future__ import annotations

import struct
import sys
import zlib

BG = (63, 81, 181)
FG = (255, 255, 255)


def _pixels(size: int) -> bytes:
    raw = bytearray()
    top, bottom = size * 0.15, size * 0.85
    thick = size * 0.09
    for y in range(size):
        raw.append(0)  # PNG filter type 0 (None) per scanline
        u = (y - top) / (bottom - top) if bottom > top else 1.0
        for x in range(size):
            color = BG
            if 0.0 <= u <= 1.0:
                left = size * 0.2 + u * (size * 0.3)
                right = size * 0.8 - u * (size * 0.3)
                if abs(x - left) < thick or abs(x - right) < thick:
                    color = FG
            raw += bytes(color)
    return bytes(raw)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def write_png(path: str, size: int = 256) -> None:
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit RGB
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(_pixels(size), 9))
        + _chunk(b"IEND", b"")
    )
    with open(path, "wb") as stream:
        stream.write(png)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    out = args[0] if args else "vocabloom.png"
    size = int(args[1]) if len(args) > 1 else 256
    write_png(out, size)
    print(f"make_icon: wrote {out} ({size}x{size})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
