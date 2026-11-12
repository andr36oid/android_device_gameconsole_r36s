#!/usr/bin/env python3
"""Pack effective profile BMP sets once, preserving every resolved byte.

Run after all profile/logo/charging generation and aliases, on the private BOOT
staging tree. Root U-Boot files remain ordinary BMPs. No art is regenerated.
"""
import argparse
import hashlib
import json
import re
import struct
from pathlib import Path

PICTURES = ("logo.bmp", "logo_kernel.bmp", "battery_0.bmp", "battery_1.bmp",
            "battery_2.bmp", "battery_3.bmp", "battery_fail.bmp")
SET_NAME = re.compile(r"[0-9]{2,5}x[0-9]{2,5}(?:-[a-z0-9][a-z0-9-]{0,47})?\Z")


def dimensions(data):
    if len(data) < 54 or data[:2] != b"BM":
        raise ValueError("invalid BMP")
    width, height = struct.unpack_from("<ii", data, 18)
    if not 0 < width <= 16384 or not 0 < abs(height) <= 16384:
        raise ValueError("invalid BMP dimensions")
    return width, abs(height)


def regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing/non-regular picture: " + str(path))
    return path.read_bytes()


def resolve(root, profile, name):
    pointer = root / profile / "pictures.txt"
    if pointer.exists() or pointer.is_symlink():
        value = regular(pointer).decode("ascii").strip()
        if not SET_NAME.fullmatch(value):
            raise ValueError("invalid picture set: " + str(pointer))
        return regular(root / "Pictures" / value / name)
    local = root / profile / name
    return regular(local if local.exists() or local.is_symlink() else root / name)


def pack(root):
    root = Path(root)
    if (root / "Pictures").exists():
        raise ValueError("pack-pictures requires a fresh staging tree")
    profiles = []
    for line in (root / "andr36oid-profiles.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        profile = line.split("|", 1)[0]
        if not re.fullmatch(r"(?:Panels|Devices|Experimental)/[A-Za-z0-9_-]+", profile):
            raise ValueError("invalid profile " + profile)
        if not (root / profile / "rk3326-r36s-android.dtb").is_file():
            raise ValueError("profile has no DTB: " + profile)
        if profile in profiles:
            raise ValueError("duplicate profile " + profile)
        profiles.append(profile)
    if not profiles:
        raise ValueError("empty profile catalog")
    # Capture every byte before deleting any per-profile file or publishing pointers.
    roots = {name: regular(root / name) for name in PICTURES}
    expected = {profile: {name: resolve(root, profile, name) for name in PICTURES}
                for profile in sorted(profiles)}
    groups = {}
    used = set()
    assignments = {}
    for profile, files in expected.items():
        dims = {dimensions(data) for data in files.values()}
        if len(dims) != 1:
            raise ValueError("mixed picture dimensions in " + profile)
        signature = tuple(hashlib.sha256(files[name]).hexdigest() for name in PICTURES)
        if signature not in groups:
            width, height = dims.pop()
            base = f"{width}x{height}"
            name = base
            if name in used:
                slug = profile.split("/")[-1].lower()[:48]
                name = base + "-" + slug
            if name in used or not SET_NAME.fullmatch(name):
                raise ValueError("ambiguous picture set name for " + profile)
            used.add(name)
            groups[signature] = {"name": name, "files": files, "profiles": []}
        groups[signature]["profiles"].append(profile)
        assignments[profile] = groups[signature]["name"]
    # Validate/snapshot completely before mutating the private build directory.
    old_bytes = sum(p.stat().st_size for p in root.rglob("*.bmp"))
    for group in groups.values():
        directory = root / "Pictures" / group["name"]
        directory.mkdir(parents=True)
        for name, data in group["files"].items():
            (directory / name).write_bytes(data)
    for profile, name in assignments.items():
        (root / profile / "pictures.txt").write_text(name + "\n", encoding="ascii")
    for profile in profiles:
        for name in PICTURES:
            (root / profile / name).unlink(missing_ok=True)
    for profile, files in expected.items():
        for name, data in files.items():
            if resolve(root, profile, name) != data:
                raise ValueError("picture readback differs: " + profile + "/" + name)
    for name, data in roots.items():
        if regular(root / name) != data:
            raise ValueError("root picture changed: " + name)
    after = sum(p.stat().st_size for p in root.rglob("*.bmp"))
    return {"format": "pictures-1", "profiles": len(profiles),
            "resolved_files_byte_identical": len(profiles) * len(PICTURES),
            "root_files_unchanged": list(PICTURES), "before_bmp_bytes": old_bytes,
            "after_bmp_bytes": after, "saved_bmp_bytes": old_bytes - after,
            "sets": [{"name": g["name"], "profiles": g["profiles"],
                      "bytes": sum(map(len, g["files"].values())),
                      "sha256": {n: hashlib.sha256(d).hexdigest()
                                 for n, d in g["files"].items()}}
                     for g in groups.values()]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    result = pack(args.boot)
    if args.report:
        args.report.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
