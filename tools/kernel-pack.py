#!/usr/bin/env python3
"""Final BOOT packaging only: deterministic KGZ1 pair and checked boot scripts.
Raw kernel build artifacts are immutable inputs. Never mounts or uses sync().
"""
import argparse, gzip, hashlib, json, struct, zlib
from pathlib import Path
MAXRAW=64<<20; MAXGZ=16<<20; MAGIC=b'A36KGZ1\0'

def header(raw):
    if not 64<=len(raw)<=MAXRAW or raw[56:60]!=b'ARMd':raise ValueError('ARM64 Image magic/length')
    text,size,flags=struct.unpack_from('<QQQ',raw,8)
    if text not in (0,0x80000) or not len(raw)<=size<=MAXRAW or flags!=0xa:raise ValueError('unsupported ARM64 memory contract')
    return text,size,flags

def make(raw):
    text,size,flags=header(raw)
    gz=gzip.compress(raw,compresslevel=6,mtime=0)
    if not 18<len(gz)<=MAXGZ or gz[:4]!=b'\x1f\x8b\x08\0':raise ValueError('gzip memory/header contract')
    meta=MAGIC+struct.pack('<II',len(gz),len(raw))+struct.pack('>II',zlib.crc32(gz),zlib.crc32(raw))+struct.pack('<QQQ',size,text,flags)
    return gz,meta+struct.pack('>I',zlib.crc32(meta))

def verify(gz,meta):
    if len(meta)!=52 or meta[:8]!=MAGIC or zlib.crc32(meta[:48])!=struct.unpack_from('>I',meta,48)[0]:raise ValueError('metadata checksum/header')
    zn,rn=struct.unpack_from('<II',meta,8); gc,rc=struct.unpack_from('>II',meta,16);size,text,flags=struct.unpack_from('<QQQ',meta,24)
    if not 18<zn<=MAXGZ or not 64<=rn<=size<=MAXRAW or text not in (0,0x80000) or flags!=0xa:raise ValueError('metadata bounds')
    if len(gz)!=zn or gz[:4]!=b'\x1f\x8b\x08\0' or zlib.crc32(gz)!=gc:raise ValueError('compressed checksum/header/length')
    z=zlib.decompressobj(16+zlib.MAX_WBITS); raw=z.decompress(gz,rn+1)
    if len(raw)!=rn or not z.eof or z.unused_data or z.unconsumed_tail or zlib.crc32(raw)!=rc or header(raw)!=(text,size,flags):raise ValueError('decoded kernel checksum/header/length')
    return raw

def script(text,loader):
    existing='setenv a36_load_kernel ' in text
    if existing:
        if loader.strip() not in text:raise ValueError('stale/modified checked kernel loader')
        text=text.replace(loader.rstrip()+'\n','',1)
    lines=text.splitlines(keepends=True)
    if not lines or lines[0].strip()!='odroidgoa-uboot-config':raise ValueError('boot script header')
    out=[];count=0
    for line in lines:
        if line.strip()=='load mmc ${bootpart} ${kernel_addr_r} Image':continue
        if not existing and line.strip()=='booti ${kernel_addr_r} ${ramdisk_addr_r} ${fdt_addr_r}':
            indent=line[:len(line)-len(line.lstrip())]
            out.extend([indent+'if run a36_load_kernel; then\n',indent+'    '+line.strip()+'\n',indent+'fi\n',indent+'run a36_kernel_fail\n',indent+'while true; do sleep 1; done\n']);count+=1
        else:out.append(line)
    text=''.join(out)
    if existing:count=text.count('if run a36_load_kernel; then')
    if count!=2:raise ValueError('expected normal and recovery kernel load paths')
    marker='if test "${go_recovery}" = "yes"\nthen\n'
    if text.count(marker)!=1:raise ValueError('expected final recovery branch')
    return text.replace(marker,loader.rstrip()+'\n'+marker,1)

def check_scripts(boot,loader):
    for path in [boot/'boot.ini',boot/'boot.ini-android',*boot.glob('Panels/*/boot.ini*'),*boot.glob('Devices/*/boot.ini*'),*boot.glob('Experimental/*/boot.ini*')]:
        if not path.exists():continue
        text=path.read_text()
        if loader.strip() not in text or text.count('if run a36_load_kernel; then')!=2 or 'load mmc ${bootpart} ${kernel_addr_r} Image\n' in text:raise ValueError('script lacks checked kernel contract: '+str(path))

def main():
    p=argparse.ArgumentParser();p.add_argument('--loader',required=True,type=Path);p.add_argument('--scripts-only',action='store_true');p.add_argument('image',type=Path);p.add_argument('boot',type=Path);a=p.parse_args()
    loader=a.loader.read_text()
    if a.scripts_only:
        for file in [a.boot/'boot.ini-android',a.boot/'Experimental/R36-Ultra-X/boot.ini-android',a.boot/'Experimental/R36-Ultra-X/boot.ini']:
            if file.exists():file.write_text(script(file.read_text(),loader))
        return
    check_scripts(a.boot,loader)
    raw=a.image.read_bytes();gz,meta=make(raw)
    assert verify(gz,meta)==raw
    for name in ['Image','Image.gz','Image.gz.meta']:
        path=a.boot/name
        if path.is_symlink():raise ValueError('kernel output symlink')
        path.unlink(missing_ok=True)
    (a.boot/'Image.gz').write_bytes(gz);(a.boot/'Image.gz.meta').write_bytes(meta)
    print(json.dumps(dict(raw_bytes=len(raw),gzip_bytes=len(gz),metadata_bytes=len(meta),raw_sha256=hashlib.sha256(raw).hexdigest(),gzip_sha256=hashlib.sha256(gz).hexdigest(),metadata_sha256=hashlib.sha256(meta).hexdigest())))
if __name__=='__main__':main()
