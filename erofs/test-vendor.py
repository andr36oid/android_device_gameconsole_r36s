#!/usr/bin/env python3
"""Real ext4/EROFS conversion, metadata and corruption checks (no mounts)."""
import os
import hashlib
import re
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
os.environ["PATH"] = os.environ.get("PATH", "") + ":/sbin:/usr/sbin"
sys.path.insert(0, str(HERE.parents[1] / "common/hotfix/tools"))
import hotfix_delta as delta


def pinned_tools():
    root = Path(os.environ.get("A36_EROFS_TOOLS_DIR", "/andr36oid/tooling/erofs-utils"))
    env = {**os.environ, "EROFS_AUTHORITATIVE": "1"}
    for name, default in (("MKFS_EROFS", root / "mkfs.erofs"),
                          ("FSCK_EROFS", root / "fsck.erofs"),
                          ("DUMP_EROFS", root / "dump.erofs"),
                          ("DEBUGFS", Path("/usr/sbin/debugfs")),
                          ("MKE2FS", Path("/usr/sbin/mke2fs"))):
        path = Path(env.get(name, str(default))).resolve(strict=True)
        if not os.access(path, os.X_OK):
            raise RuntimeError("test tool is not executable: " + str(path))
        env[name] = str(path)
        print(name + "=" + str(path) + " sha256=" + hashlib.sha256(path.read_bytes()).hexdigest(), flush=True)
    return env


class VendorTest(unittest.TestCase):
    def test_real_metadata_and_readback(self):
        env = pinned_tools()
        with tempfile.TemporaryDirectory(prefix="vendor-erofs-test.") as tmp:
            work = Path(tmp)
            tree = work / "tree"
            (tree / "etc/private").mkdir(parents=True)
            (tree / "etc/private/config").write_bytes(bytes(range(256)) * 100)
            os.link(tree / "etc/private/config", tree / "hard-link")
            (tree / "short-link").symlink_to("etc/private/config")
            (tree / "long-link").symlink_to("../" * 40 + "target")
            raw, out = work / "vendor.ext4", work / "vendor.erofs"
            with raw.open("wb") as f:
                f.truncate(16 << 20)
            subprocess.run([env["MKE2FS"], "-q", "-F", "-t", "ext4", "-d", str(tree), str(raw)], check=True)
            long_attr = work / "long-attr"
            long_attr.write_bytes(bytes(range(256)) * 3)
            caps = work / "caps"
            caps.write_bytes(bytes.fromhex("0000000200040000000000000000000000000000"))
            commands = work / "commands"
            commands.write_text(
                'set_inode_field /etc uid 1234\nset_inode_field /etc gid 2345\n'
                'set_inode_field /etc mode 040710\n'
                'set_inode_field /etc/private/config uid 3456\n'
                'set_inode_field /etc/private/config mode 0104751\n'
                'ea_set /etc security.selinux u:object_r:vendor_configs_file:s0\n'
                f'ea_set -f {long_attr} /etc/private/config user.long\n'
                f'ea_set -f {caps} /etc/private/config security.capability\n')
            subprocess.run([env["DEBUGFS"], "-w", "-f", str(commands), str(raw)],
                           check=True, capture_output=True)
            subprocess.run(["bash", str(HERE / "ext4-to-erofs.sh"), str(raw), str(out)],
                           check=True, env=env)
            def inode(path):
                text = subprocess.check_output([env["DUMP_EROFS"], "--path=" + path, str(out)], text=True)
                found = re.search(r"NID: (\d+)\s+Links: (\d+)", text)
                self.assertIsNotNone(found, text)
                return tuple(map(int, found.groups()))
            self.assertEqual(inode("/hard-link"), inode("/etc/private/config"))
            self.assertEqual(inode("/hard-link")[1], 2)
            meta = work / "meta"
            meta.mkdir()
            with mock.patch.dict(os.environ, env):
                entries = delta.ext4_tree(raw, meta)
            self.assertEqual(entries["/etc"].uid, 1234)
            self.assertEqual(entries["/etc"].gid, 2345)
            self.assertEqual(stat.S_IMODE(entries["/etc"].mode), 0o710)
            self.assertEqual(entries["/etc/private/config"].attrs["user.long"], long_attr.read_bytes())
            self.assertEqual(entries["/hard-link"].attrs["security.capability"], caps.read_bytes())
            self.assertIs(entries["/hard-link"], entries["/etc/private/config"])
            # Readback checks are mandatory, not just a successful mkfs exit.
            with out.open("r+b") as image:
                image.seek(1024)
                image.write(b"BAD!")
            failed = subprocess.run([sys.executable, str(HERE / "ext4-image-tar.py"),
                                     str(raw), "--verify", str(out), "--fsck", env.get("FSCK_EROFS", "fsck.erofs")],
                                    capture_output=True)
            self.assertNotEqual(failed.returncode, 0)


if __name__ == "__main__":
    unittest.main()
