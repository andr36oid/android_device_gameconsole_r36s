#!/usr/bin/env python3
"""RGB10 Max 2 uses the R50S loader panel with GO3 flags and PWM levels."""
from pathlib import Path
import runpy
import sys

base, kernel, output = sys.argv[1:]
api = runpy.run_path(str(Path(__file__).with_name('mk-uboot-dtb.py')))
load, save, index = (api[n] for n in ('load', 'save', 'index'))
kr, _, _ = load(kernel)
br, reserve, cpu = load(base)
kn, _ = index(kr)
bn, _ = index(br)
panel = '/dsi@ff450000/panel@0'
if kn['/'].get('model') != b'Powkiddy RGB10 Max 2\0':
    raise SystemExit('Expected the RGB10 Max 2 kernel DTB')
for key in ('compatible', 'dsi,lanes', 'dsi,format', 'panel-init-sequence',
            'panel-exit-sequence'):
    if kn[panel].get(key) != bn[panel].get(key):
        raise SystemExit('R50S and RGB10 Max 2 panel mismatch: ' + key)
bn[panel].set('dsi,flags', kn[panel].get('dsi,flags'))
for key in ('brightness-levels', 'default-brightness-level'):
    bn['/backlight'].set(key, kn['/backlight'].get(key))
save(output, br, reserve, cpu)
