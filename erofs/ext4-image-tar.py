#!/usr/bin/env python3
"""Authoritative ext4 metadata -> PAX; optionally verify the EROFS readback.

No host chown/xattr support is required. Inode metadata and all xattr bytes come
from debugfs, never from rdump's host directory metadata.
"""
import argparse
import json
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "common/hotfix/tools"))
from hotfix_delta import Erofs, ext4_tree


def emit(entries):
    links = {}
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT) as archive:
        for path, entry in sorted(entries.items()):
            item = tarfile.TarInfo("." if path == "/" else path[1:])
            item.uid, item.gid, item.mode = entry.uid, entry.gid, stat.S_IMODE(entry.mode)
            item.mtime = 0
            item.pax_headers = {"SCHILY.xattr." + name: value.decode("utf-8", "surrogateescape")
                                for name, value in entry.attrs.items()}
            if stat.S_ISDIR(entry.mode):
                item.type = tarfile.DIRTYPE
            elif stat.S_ISLNK(entry.mode):
                item.type, item.linkname = tarfile.SYMTYPE, entry.link
            elif stat.S_ISREG(entry.mode):
                if id(entry) in links:
                    item.type, item.linkname = tarfile.LNKTYPE, links[id(entry)]
                else:
                    links[id(entry)] = item.name
                    item.size = entry.size
                    with entry.source.open("rb") as source:
                        archive.addfile(item, source)
                    continue
            else:
                # Android vendor/system should contain no live device nodes.
                # Fail rather than invent device major/minor numbers.
                raise ValueError("unsupported special inode: " + path)
            archive.addfile(item)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ext4", type=Path)
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--fsck", default="fsck.erofs")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="ext4-image-tar.") as tmp:
        work = Path(tmp)
        entries = ext4_tree(args.ext4, work)
        if not args.verify:
            emit(entries)
            return
        extracted = work / "readback"
        subprocess.run([args.fsck, "--no-preserve", "--extract=" + str(extracted), str(args.verify)],
                       check=True, stdout=sys.stderr)
        with args.verify.open("rb") as image:
            actual = Erofs(image).tree(extracted)
        if entries.keys() != actual.keys():
            raise ValueError("EROFS path set differs from ext4")
        for path, entry in entries.items():
            if entry.signature() != actual[path].signature():
                fields = ("mode", "uid", "gid", "content", "link", "attrs")
                changed = [name for name in fields if getattr(entry, name) != getattr(actual[path], name)]
                raise ValueError("EROFS metadata/content differs at " + path + ": " + ", ".join(changed))
        print(json.dumps({"verified_paths": len(entries), "metadata_content_xattrs": "identical"}))


if __name__ == "__main__":
    main()
