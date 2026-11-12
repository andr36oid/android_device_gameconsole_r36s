#!/usr/bin/env python3
"""Recompress legacy uImage initramfs payloads with common-reader gzip level 9.

Keep an existing gzip stream when it is smaller. U-Boot's -C none wrapper is
retained; the kernel, not U-Boot, decompresses the initramfs payload.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import zlib

NAMES = ("ramdisk.uimg", "ramdisk-stock.uimg", "ramdisk-recovery.uimg")


def repack(data):
    if len(data) < 64:
        raise ValueError("truncated legacy uImage")
    header = list(struct.unpack(">7I4B32s", data[:64]))
    if header[0] != 0x27051956 or tuple(header[7:11]) != (5, 22, 3, 0):
        raise ValueError("expected Linux/arm64/ramdisk legacy uImage with -C none")
    check = bytearray(data[:64])
    check[4:8] = b"\0" * 4
    if zlib.crc32(check) != header[1]:
        raise ValueError("uImage header CRC mismatch")
    payload = data[64:]
    if len(payload) != header[3] or zlib.crc32(payload) != header[6]:
        raise ValueError("uImage payload size/CRC mismatch")
    if not payload.startswith(b"\x1f\x8b"):
        raise ValueError("expected current gzip initramfs; refusing an unknown payload format")
    raw = gzip.decompress(payload)
    if not raw.startswith((b"070701", b"070702", b"070707")):
        raise ValueError("gzip payload is not a cpio initramfs")
    packed = gzip.compress(raw, compresslevel=9, mtime=0)
    chosen = min((payload, packed), key=len)
    if gzip.decompress(chosen) != raw:
        raise ValueError("ramdisk compression readback mismatch")
    if chosen == payload:
        result = data
    else:
        header[1], header[3], header[6] = 0, len(chosen), zlib.crc32(chosen)
        header[1] = zlib.crc32(struct.pack(">7I4B32s", *header))
        result = struct.pack(">7I4B32s", *header) + chosen
    return result, {"before": len(data), "after": len(result), "raw_bytes": len(raw),
                    "cpio_sha256": hashlib.sha256(raw).hexdigest(),
                    "gzip9_payload_bytes": len(packed), "existing_payload_bytes": len(payload),
                    "kept_existing": chosen == payload}


def transform(root):
    pending = [(root / name, *repack((root / name).read_bytes())) for name in NAMES]
    for path, data, _ in pending:
        path.write_bytes(data)
    return {"format": "gzip9", "wrapper": "legacy Linux/arm64/ramdisk/-C none",
            "files": [{"path": path.name, **report} for path, _, report in pending]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.report.write_text(json.dumps(transform(args.boot), indent=2) + "\n")
