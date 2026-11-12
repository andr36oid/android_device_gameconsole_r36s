#!/usr/bin/env python3
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("gate", Path(__file__).with_name("check-userdata-compression.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class GateTest(unittest.TestCase):
    def test_all_actual_kernels_and_negative_members(self):
        paths = [Path("/array/5.10-port/artifacts") / name / "gcc" / variant
                 for name in ("KERNEL-F2FS31-20261112", "KERNEL-HYBRID419-F2FS31-20261112")
                 for variant in ("g2", "g7")]
        with tempfile.TemporaryDirectory(prefix="compression-gate.") as tmp:
            root = Path(tmp)
            manifest = root / "set.json"
            def write(values): manifest.write_text(json.dumps({"format": 1, "kernels": list(map(str, values))}))
            write(paths)
            self.assertEqual(gate.check(manifest, paths[0] / "Image"), 4)
            for index in range(4):
                bad = root / str(index)
                bad.mkdir()
                for name in ("Image", "kernel.config", "build-identity.json", "kernel-features.txt"):
                    shutil.copyfile(paths[index] / name, bad / name)
                members = paths.copy()
                members[index] = bad
                write(members)
                (bad / "kernel-features.txt").write_text("f2fs_compression=none\n")
                with self.subTest(index=index), self.assertRaises(ValueError): gate.check(manifest)
                shutil.copyfile(paths[index] / "kernel-features.txt", bad / "kernel-features.txt")
                with (bad / "Image").open("r+b") as f: f.write(b"bad!")
                with self.assertRaises(ValueError): gate.check(manifest)
            write([])
            with self.assertRaises(ValueError): gate.check(manifest)
            write(paths)
            alien = root / "alien"
            alien.write_bytes(b"wrong kernel")
            with self.assertRaises(ValueError): gate.check(manifest, alien)


if __name__ == "__main__":
    unittest.main()
