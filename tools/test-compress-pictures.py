#!/usr/bin/env python3
"""Decode candidates with the actual shipped U-Boot C source, with guard bytes."""
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from PIL import Image

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("compress", HERE / "compress-pictures.py")
codec = importlib.util.module_from_spec(spec)
spec.loader.exec_module(codec)


class DecoderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="uboot-bmp-test.")
        cls.root = Path(cls.tmp.name)
        uboot = Path(os.environ.get("A36_UBOOT_SOURCE", "/andr36oid/work/u-boot"))
        (cls.root / "asm").mkdir()
        (cls.root / "config.h").write_text("")
        (cls.root / "common.h").write_text('''#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t __u8; typedef uint16_t __u16; typedef uint32_t __u32;
typedef unsigned short ushort;
#define __packed __attribute__((packed))
#define ALIGN(x,a) (((x)+(a)-1)&~((a)-1))
''')
        (cls.root / "asm/unaligned.h").write_text('''static inline uint16_t get_unaligned_le16(const void *p) {uint16_t x;memcpy(&x,p,2);return x;}
static inline uint32_t get_unaligned_le32(const void *p) {uint32_t x;memcpy(&x,p,4);return x;}
''')
        shutil.copyfile(uboot / "include/bmp_layout.h", cls.root / "bmp_layout.h")
        (cls.root / "main.c").write_text('''#include "common.h"
#include <assert.h>
int bmpdecoder(void*,void*,int);
int main(int n,char **v){assert(n==3);FILE *f=fopen(v[1],"rb");assert(f);fseek(f,0,SEEK_END);long z=ftell(f);rewind(f);unsigned char *b=calloc(z+16,1);assert(b&&fread(b,1,z,f)==(size_t)z);fclose(f);uint32_t w,h;memcpy(&w,b+18,4);memcpy(&h,b+22,4);size_t size=(size_t)w*h*2;unsigned char *d=malloc(size+128);assert(d);memset(d,0xa5,size+128);assert(!bmpdecoder(b,d+64,16));for(int i=0;i<64;i++)assert(d[i]==0xa5&&d[size+64+i]==0xa5);f=fopen(v[2],"wb");assert(f&&fwrite(d+64,1,size,f)==size);fclose(f);free(b);free(d);}
''')
        cls.decoder = cls.root / "decode"
        subprocess.run(["cc", "-std=gnu11", "-O2", "-I" + str(cls.root),
                        str(uboot / "drivers/video/drm/bmp_helper.c"),
                        str(cls.root / "main.c"), "-o", str(cls.decoder)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def check_image(self, image):
        source = io.BytesIO()
        image.save(source, "BMP")
        packed, indexed, metrics = codec.encode(source.getvalue())
        path, out = self.root / "candidate.bmp", self.root / "decoded.raw"
        path.write_bytes(packed)
        subprocess.run([str(self.decoder), str(path), str(out)], check=True)
        expected = bytearray()
        # bmp_helper intentionally produces BGR565; U-Boot enables rb_swap.
        for r, g, b in indexed.convert("RGB").getdata():
            expected.extend((((b >> 3) << 11) | ((g >> 2) << 5) | (r >> 3)).to_bytes(2, "little"))
        self.assertEqual(out.read_bytes(), expected)
        self.assertEqual(Image.open(path).convert("RGB").tobytes(), indexed.convert("RGB").tobytes())
        self.assertEqual(codec.encode(source.getvalue())[0], packed)
        return metrics

    def test_rows_colors_and_long_runs(self):
        for width, height in ((1, 1), (3, 7), (255, 2), (256, 3), (640, 480), (480, 854)):
            image = Image.new("RGB", (width, height))
            pixels = image.load()
            for y in range(height):
                for x in range(width):
                    pixels[x, y] = ((y * 31) % 256, (x // 100) * 24, (x % 3) * 100)
            self.check_image(image)

    def test_kernel_logo_and_dedup_resolution(self):
        root = self.root / "boot"
        (root / "Pictures/640x480").mkdir(parents=True)
        source = io.BytesIO()
        Image.new("RGB", (640, 480), (240, 60, 20)).save(source, "BMP")
        original = source.getvalue()
        for directory in (root, root / "Pictures/640x480"):
            (directory / "logo.bmp").write_bytes(original)
            (directory / "logo_kernel.bmp").write_bytes(original)
        result = codec.compress(root)
        self.assertLess(result["after"], result["before"])
        self.assertEqual((root / "logo.bmp").read_bytes(), (root / "Pictures/640x480/logo.bmp").read_bytes())
        self.assertEqual((root / "logo_kernel.bmp").read_bytes(), original)
        self.assertEqual((root / "Pictures/640x480/logo_kernel.bmp").read_bytes(), original)

    def test_actual_art(self):
        art = os.environ.get("A36_BMP_ART")
        if not art:
            self.skipTest("set A36_BMP_ART to decode all actual BOOT pictures")
        for path in sorted(Path(art).rglob("*.bmp")):
            if path.name in codec.NAMES:
                with self.subTest(path=path):
                    self.check_image(Image.open(path).convert("RGB"))


if __name__ == "__main__":
    unittest.main()
