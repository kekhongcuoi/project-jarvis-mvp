"""Generate the app icon from a small in-repository shape."""

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "apps" / "desktop" / "src-tauri" / "icons" / "icon.ico"


def png_chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def icon():
    size = 64
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            distance = (x - 31.5) ** 2 + (y - 31.5) ** 2
            if distance <= 12 ** 2:
                color = (228, 255, 215, 255)
            elif 20 ** 2 <= distance <= 28 ** 2:
                color = (173, 246, 121, 255)
            elif distance <= 28 ** 2:
                color = (37, 64, 35, 255)
            else:
                color = (0, 0, 0, 0)
            raw.extend(color)
    png = (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + png_chunk(b"IDAT", zlib.compress(raw, 9)) + png_chunk(b"IEND", b""))
    directory = struct.pack("<HHHBBBBHHII", 0, 1, 1, size, size, 0, 0, 1, 32, len(png), 22)
    ICON.parent.mkdir(parents=True, exist_ok=True)
    ICON.write_bytes(directory + png)
    ICON.with_suffix(".png").write_bytes(png)


if __name__ == "__main__":
    icon()
