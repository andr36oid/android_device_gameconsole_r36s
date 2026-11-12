#!/usr/bin/env python3
import gzip
import importlib.util
from pathlib import Path
import struct
import unittest
import zlib

spec = importlib.util.spec_from_file_location("ramdisk", Path(__file__).with_name("repack-ramdisks.py"))
codec = importlib.util.module_from_spec(spec)
spec.loader.exec_module(codec)


def image(raw, level):
    payload = gzip.compress(raw, compresslevel=level, mtime=0)
    h = [0x27051956, 0, 1234, len(payload), 0, 0, zlib.crc32(payload), 5, 22, 3, 0, b"test"]
    h[1] = zlib.crc32(struct.pack(">7I4B32s", *h))
    return struct.pack(">7I4B32s", *h) + payload


class RepackTest(unittest.TestCase):
    def test_header_cpio_and_readback(self):
        raw = b"070701" + bytes(range(256)) * 1000
        before = image(raw, 1)
        after, report = codec.repack(before)
        self.assertLess(len(after), len(before))
        self.assertEqual(after[8:12], before[8:12])  # uImage timestamp preserved
        self.assertEqual(after[16:24], before[16:24])  # load/entry unchanged
        self.assertEqual(after[28:64], before[28:64])  # OS/arch/type/compression/name
        self.assertEqual(gzip.decompress(after[64:]), raw)
        self.assertEqual(codec.repack(after)[0], after)
        self.assertEqual(report["raw_bytes"], len(raw))

    def test_already_best_is_byte_identical(self):
        original = image(b"070701" + b"abc" * 10000, 9)
        self.assertEqual(codec.repack(original)[0], original)

    def test_corrupt_header_payload_truncation_and_type(self):
        original = image(b"070701" + b"abc" * 10000, 1)
        for pos in (0, 4, 12, 28, 31, 80):
            bad = bytearray(original)
            bad[pos] ^= 1
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                codec.repack(bytes(bad))
        with self.assertRaises(ValueError):
            codec.repack(original[:-1])


if __name__ == "__main__":
    unittest.main()
