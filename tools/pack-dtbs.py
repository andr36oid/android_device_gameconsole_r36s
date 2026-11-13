#!/usr/bin/env python3
"""Build a deterministic, two-kernel DTB pack from four assembled BOOT trees."""
import argparse
import hashlib
import json
import re
import struct
import zipfile
from pathlib import Path

ROOT = ('rk3326-r36s-android.dtb', 'rg351mp-kernel.dtb', 'rg351p-kernel.dtb',
        'rg351v-kernel.dtb', 'rg351mp-uboot.dtb', 'rg351p-uboot.dtb', 'rg351v-uboot.dtb')
PROFILE = re.compile(r'(?:Devices|Panels|Experimental)/[A-Za-z0-9_-]+\Z')
SET = re.compile(r'[0-9]{2,5}x[0-9]{2,5}(?:-[a-z0-9][a-z0-9-]{0,47})?\Z')


def regular(p, limit):
    if p.is_symlink() or not p.is_file() or p.stat().st_size > limit:
        raise ValueError('missing, oversized or non-regular file: ' + str(p))
    return p.read_bytes()


def collect(root):
    root = Path(root)
    info = regular(root / 'andr36oid-build-v2.txt', 65536).decode('utf-8')
    props = dict(line.split('=', 1) for line in info.splitlines() if '=' in line)
    catalog = regular(root / 'andr36oid-profiles.txt', 1 << 20)
    files = {'andr36oid-profiles.txt': catalog}
    pictures = {}
    for name in ROOT:
        files['root/' + name] = regular(root / name, 4 << 20)
    seen = set()
    for line in catalog.decode('utf-8').splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        profile = line.split('|')[0]
        if not PROFILE.fullmatch(profile) or profile in seen:
            raise ValueError('invalid/duplicate profile: ' + profile)
        seen.add(profile)
        paths = sorted((root / profile).glob('*.dtb'))
        if not paths or not (root / profile / 'rk3326-r36s-android.dtb').is_file():
            raise ValueError('incomplete profile: ' + profile)
        for p in paths:
            files[profile + '/' + p.name] = regular(p, 4 << 20)
        picture = regular(root / profile / 'pictures.txt', 256).decode('ascii').strip()
        if not SET.fullmatch(picture):
            raise ValueError('invalid picture set: ' + profile)
        pictures[profile] = picture
    if not seen:
        raise ValueError('empty profile catalogue')
    for name, data in files.items():
        if name.endswith('.dtb') and (len(data) < 40 or data[:4] != b'\xd0\x0d\xfe\xed'
                                    or not 40 <= struct.unpack_from('>I', data, 4)[0] <= len(data)):
            raise ValueError('invalid DTB: ' + name)
    return props, files, pictures


def pack(roots, output, revision=1, kernel_build=31):
    if revision < 1 or kernel_build < 1:
        raise ValueError('revision/kernel build must be positive')
    lines = {}
    payload = {}
    version = incremental = None
    for kernel in ('4.19', '5.10'):
        a, files, pictures = collect(roots[kernel + '-gles'])
        b, other, other_pictures = collect(roots[kernel + '-vulkan'])
        if a.get('kernel_line') != kernel or b.get('kernel_line') != kernel:
            raise ValueError('wrong kernel line: ' + kernel)
        if files != other or pictures != other_pictures:
            differences = sorted(k for k in files.keys() | other.keys() if files.get(k) != other.get(k))
            raise ValueError('GLES/Vulkan DTBs or catalogue differ on ' + kernel + ': ' + ', '.join(differences))
        for info in (a, b):
            v, i = info.get('ro.andr36oid.version'), info.get('ro.product.build.version.incremental')
            if not v or not i or version is not None and (version, incremental) != (v, i):
                raise ValueError('four BOOT trees do not belong to one system build')
            version, incremental = v, i
        lines[kernel] = {'kernel_build': kernel_build, 'picture_sets': pictures,
                         'files': {n: {'size': len(d), 'sha256': hashlib.sha256(d).hexdigest()}
                                   for n, d in sorted(files.items())}}
        payload.update({kernel + '/' + n: d for n, d in files.items()})
    manifest = {'format': 1, 'version': version, 'revision': revision,
                'compatible_builds': [incremental], 'lines': lines}
    data = (json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode()
    payload['manifest.json'] = data
    output = Path(output)
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, content in sorted(payload.items()):
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, content, compresslevel=9)
    with zipfile.ZipFile(output) as z:
        if set(z.namelist()) != set(payload) or any(z.read(n) != d for n, d in payload.items()):
            raise ValueError('pack readback differs')
    output.with_name('manifest.json').write_bytes(data)
    return manifest


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for kernel in ('4.19', '5.10'):
        for gpu in ('gles', 'vulkan'):
            p.add_argument('--' + kernel + '-' + gpu, required=True, dest=kernel + '-' + gpu)
    p.add_argument('--output', required=True)
    p.add_argument('--revision', type=int, default=1)
    p.add_argument('--kernel-build', type=int, default=31)
    args = vars(p.parse_args())
    result = pack(args, args['output'], args['revision'], args['kernel_build'])
    print(json.dumps({'version': result['version'], 'revision': result['revision'],
                      'files': {k: len(v['files']) for k, v in result['lines'].items()}}, sort_keys=True))
