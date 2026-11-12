#!/usr/bin/env python3
import importlib.util
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("pictures", Path(__file__).with_name("pack-pictures.py"))
pictures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pictures)


def bmp(width, height, color=0):
    data = bytearray(54 + width * height * 3)
    data[:2] = b"BM"
    struct.pack_into("<I", data, 2, len(data))
    struct.pack_into("<IiiHH", data, 14, 40, width, height, 1, 24)
    data[54:] = bytes([color]) * (len(data) - 54)
    return bytes(data)


class PicturesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.profiles = ["Panels/Panel0", "Devices/Wide", "Experimental/Wide-Turned"]
        (self.root / "andr36oid-profiles.txt").write_text("".join(p + "|test|test|\n" for p in self.profiles))
        for name in pictures.PICTURES:
            (self.root / name).write_bytes(bmp(64, 48))
        for number, profile in enumerate(self.profiles):
            d = self.root / profile
            d.mkdir(parents=True)
            (d / "rk3326-r36s-android.dtb").write_bytes(b"dtb" + bytes([number]))
            if number:
                for name in pictures.PICTURES:
                    (d / name).write_bytes(bmp(80, 60, number))

    def test_all_effective_files_and_variant_are_preserved(self):
        before = {(p, n): pictures.resolve(self.root, p, n)
                  for p in self.profiles for n in pictures.PICTURES}
        dtbs = {p: (self.root / p / "rk3326-r36s-android.dtb").read_bytes() for p in self.profiles}
        result = pictures.pack(self.root)
        self.assertEqual(21, result["resolved_files_byte_identical"])
        self.assertEqual({"64x48", "80x60", "80x60-wide-turned"}, {s["name"] for s in result["sets"]})
        for (p, n), data in before.items():
            self.assertEqual(data, pictures.resolve(self.root, p, n))
            self.assertFalse((self.root / p / n).exists())
        for p, data in dtbs.items():
            self.assertEqual(data, (self.root / p / "rk3326-r36s-android.dtb").read_bytes())
        for n in pictures.PICTURES:
            self.assertEqual(bmp(64, 48), (self.root / n).read_bytes())

    def test_missing_picture_does_not_mutate(self):
        (self.root / "battery_fail.bmp").unlink()
        with self.assertRaises(ValueError):
            pictures.pack(self.root)
        self.assertFalse((self.root / "Pictures").exists())
        self.assertTrue((self.root / "Devices/Wide/logo.bmp").exists())

    def test_mixed_dimensions_rejected_before_mutation(self):
        (self.root / "Devices/Wide/logo.bmp").write_bytes(bmp(60, 80))
        with self.assertRaisesRegex(ValueError, "mixed"):
            pictures.pack(self.root)
        self.assertFalse((self.root / "Pictures").exists())

    def test_authoritative_pointer_cannot_escape_or_fall_back(self):
        pointer = self.root / self.profiles[0] / "pictures.txt"
        for value in ["../../Devices/Wide", "80x60\n64x48", "80x60/bad", "80x60"]:
            pointer.write_text(value)
            with self.assertRaises(ValueError):
                pictures.resolve(self.root, self.profiles[0], "logo.bmp")

    def test_real_shipped_boot(self):
        root = os.environ.get("PICTURES_REAL_BOOT")
        if not root:
            self.skipTest("PICTURES_REAL_BOOT is an extracted packed BOOT to transform")
        result = pictures.pack(Path(root))
        self.assertEqual(55, result["profiles"])
        self.assertEqual(385, result["resolved_files_byte_identical"])
        self.assertEqual(6, len(result["sets"]))
        self.assertEqual(77227848, result["saved_bmp_bytes"])
        report = os.environ.get("PICTURES_REPORT")
        if report:
            Path(report).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    unittest.main()
