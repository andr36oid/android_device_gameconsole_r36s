#!/usr/bin/env python3
"""Encode the U-Boot-only logo/charging art as 8-bit RLE8 BMPs.

logo_kernel.bmp stays in its proven format: the decoded palette path hands
BGR565 memory to the kernel as RGB565, unlike its U-Boot plane rb_swap setup.
No art is drawn here; palette reduction is measured in the output report.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import struct

from PIL import Image, ImageChops, ImageStat

NAMES = {"logo.bmp", "battery_0.bmp", "battery_1.bmp", "battery_2.bmp",
         "battery_3.bmp", "battery_fail.bmp"}


def encode(data):
    if len(data) < 54 or data[:2] != b"BM" or struct.unpack_from("<H", data, 28)[0] not in (24, 32):
        raise ValueError("expected an uncompressed 24/32-bit source BMP")
    if struct.unpack_from("<I", data, 30)[0] != 0:
        raise ValueError("source BMP is already compressed")
    source = Image.open(io.BytesIO(data)).convert("RGB")
    width, height = source.size
    if not (0 < width <= 4096 and 0 < height <= 4096):
        raise ValueError("unsupported picture dimensions")
    indexed = source.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    rgb_palette = indexed.getpalette()[:768]
    rgb_palette += [0] * (768 - len(rgb_palette))
    palette = bytes(c for i in range(256) for c in (*rgb_palette[i*3:i*3+3][::-1], 0))
    pixels = indexed.tobytes()
    payload = bytearray()
    for y in range(height - 1, -1, -1):
        row = pixels[y * width:(y + 1) * width]
        x = 0
        while x < width:
            end = x + 1
            while end < width and end - x < 255 and row[end] == row[x]:
                end += 1
            payload.extend((end - x, row[x]))
            x = end
        if y:
            payload.extend((0, 0))
    payload.extend((0, 1))
    offset = 54 + len(palette)
    result = (struct.pack("<2sIHHI", b"BM", offset + len(payload), 0, 0, offset) +
              struct.pack("<IiiHHIIiiII", 40, width, height, 1, 8, 1, len(payload), 0, 0, 256, 0) +
              palette + payload)
    diff = ImageChops.difference(source, indexed.convert("RGB"))
    error = ImageStat.Stat(diff)
    return result, indexed, {"width": width, "height": height,
                             "palette_mae_rgb": error.mean,
                             "palette_max_error_rgb": [v[1] for v in diff.getextrema()]}


def compress(root):
    root = Path(root)
    changes, cache = [], {}
    # Called after Pictures dedup: root files and shared sets remain normal BMPs.
    for path in sorted(root.rglob("*.bmp")):
        if path.name not in NAMES:
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("non-regular picture: " + str(path))
        original = path.read_bytes()
        key = hashlib.sha256(original).hexdigest()
        if key not in cache:
            packed, _, metrics = encode(original)
            cache[key] = packed, metrics
        packed, metrics = cache[key]
        changes.append((path, packed, {"path": str(path.relative_to(root)),
                                      "before": len(original), "after": len(packed), **metrics}))
    if not changes:
        raise ValueError("no pictures found")
    # All inputs validated before any private staging file is replaced.
    for path, packed, _ in changes:
        path.write_bytes(packed)
    return {"format": "rle8", "kernel_logo_unchanged": True,
            "before": sum(c[2]["before"] for c in changes),
            "after": sum(c[2]["after"] for c in changes),
            "files": [c[2] for c in changes]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.report.write_text(json.dumps(compress(args.boot), indent=2) + "\n")
