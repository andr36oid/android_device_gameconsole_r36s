#!/usr/bin/env python3
"""Evaluate the actual packing/product switch blocks without assembling an image."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[4]
SCRIPT = (TOP / "device/gameconsole/r36s/mkimg.sh").read_text()


class SwitchTest(unittest.TestCase):
    def test_defaults_independence_and_bad_values(self):
        block = SCRIPT[SCRIPT.index("SYSTEM_FS=${"):SCRIPT.index("TMPDIR=$(mktemp -d)")]
        names = ("ANDR36OID_VENDOR_FS", "ANDR36OID_PICTURE_FORMAT",
                 "ANDR36OID_RAMDISK_COMPRESSION", "ANDR36OID_USERDATA_COMPRESSION")
        clean = {k: v for k, v in os.environ.items() if k not in names}
        body = block + '\nprintf "%s|%s|%s|%s" "$VENDOR_FS" "$PICTURE_FORMAT" "$RAMDISK_COMPRESSION" "$USERDATA_COMPRESSION"\n'
        def run(env): return subprocess.run(["bash", "-eu", "-c", body], env=env, capture_output=True, text=True)
        defaults = ["ext4", "raw", "existing", "off"]
        self.assertEqual(run(clean).stdout, "|".join(defaults))
        for i, value in enumerate(("erofs", "rle8", "gzip9", "lz4")):
            expected = defaults.copy()
            expected[i] = value
            self.assertEqual(run({**clean, names[i]: value}).stdout, "|".join(expected))
            self.assertNotEqual(run({**clean, names[i]: "wrong"}).returncode, 0)

    def test_product_gate_rejects_missing_set(self):
        source = (TOP / "device/gameconsole/common/device.mk").read_text()
        block = source[source.index("ANDR36OID_USERDATA_COMPRESSION ?="):source.index("# Inherit from those products.")]
        with tempfile.TemporaryDirectory(prefix="compression-make.") as tmp:
            makefile = Path(tmp) / "Makefile"
            makefile.write_text(block + '\nall:\n\t@echo "packages=$(PRODUCT_PACKAGES) properties=$(PRODUCT_SYSTEM_DEFAULT_PROPERTIES)"\n')
            env = {k: v for k, v in os.environ.items()
                   if k not in ("ANDR36OID_USERDATA_COMPRESSION", "ANDR36OID_KERNEL_SET")}
            def run(extra):
                return subprocess.run(["make", "-s", "-f", str(makefile)], cwd=TOP,
                                      env={**env, **extra}, capture_output=True, text=True)
            off = run({})
            self.assertEqual(off.returncode, 0, off.stderr)
            self.assertNotIn("andr36oid-userdata-compression", off.stdout)
            missing = run({"ANDR36OID_USERDATA_COMPRESSION": "lz4"})
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("requires ANDR36OID_KERNEL_SET", missing.stderr)


if __name__ == "__main__":
    unittest.main()
