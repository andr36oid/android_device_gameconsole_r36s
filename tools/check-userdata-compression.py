#!/usr/bin/env python3
"""Require a hash-bound F2FS LZ4 capability on EVERY declared image-set kernel."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check(manifest, selected=None):
    spec = json.loads(Path(manifest).read_text())
    if spec.get("format") != 1 or not isinstance(spec.get("kernels"), list) or not spec["kernels"]:
        raise ValueError("kernel set must declare format=1 and a nonempty kernels list")
    paths, images = set(), set()
    for value in spec["kernels"]:
        path = Path(value).resolve(strict=True)
        if path in paths:
            raise ValueError("duplicate kernel in image set: " + str(path))
        paths.add(path)
        identity = json.loads((path / "build-identity.json").read_text())
        lines = (path / "kernel-features.txt").read_text().splitlines()
        if [line for line in lines if line.startswith("f2fs_compression=")] != ["f2fs_compression=lz4"] or identity.get("f2fs_compression") != "lz4":
            raise ValueError(str(path) + ": missing f2fs_compression=lz4 marker")
        digest = sha(path / "Image")
        if digest != identity["Image_sha256"] or sha(path / "kernel.config") != identity["kernel_config_sha256"]:
            raise ValueError(str(path) + ": Image/config differs from capability identity")
        config = dict(line.split("=", 1) for line in (path / "kernel.config").read_text().splitlines()
                      if line.startswith("CONFIG_") and "=" in line)
        for key in ("F2FS_FS", "F2FS_FS_COMPRESSION", "F2FS_FS_LZ4"):
            if config.get("CONFIG_" + key) != "y":
                raise ValueError(str(path) + ": not built-in: " + key)
        for key in ("LZO", "ZSTD", "LZ4HC", "LZORLE"):
            if config.get("CONFIG_F2FS_FS_" + key, "n") != "n":
                raise ValueError(str(path) + ": unsupported extra F2FS algorithm: " + key)
        images.add(digest)
    if selected is not None and sha(Path(selected)) not in images:
        raise ValueError("selected Image is absent from the declared, verified image set")
    return len(paths)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--selected-image", type=Path)
    args = parser.parse_args()
    try:
        print("PASS", check(args.manifest, args.selected_image), "kernels: f2fs_compression=lz4")
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit("REFUSE compressed userdata: " + str(error))
