#!/usr/bin/env python3
"""GRC802 stock panel, backlight and static rails on the common U-Boot DT base."""
from pathlib import Path
import runpy, struct, sys
if len(sys.argv) != 4:
    raise SystemExit('usage: mk-grc802-uboot.py BASE_UBOOT KERNEL_DTB OUTPUT')
base, kernel, output = sys.argv[1:]
# Reuse the existing FDT parser and panel transplant, including phandle remapping.
api = runpy.run_path(str(Path(__file__).with_name('mk-uboot-dtb.py')))
api['main']()  # Explicitly generate OUTPUT before the profile-specific edits.
load, save, index, u32, Node = (api[n] for n in ('load','save','index','u32','Node'))
kr, _, _ = load(kernel); br, reserve, cpu = load(output)
kn, kp = index(kr); bn, bp = index(br)
assert b'grc802,r36-ultra-x\0' in kn['/'].get('compatible')
PANEL='/dsi@ff450000/panel@0'; REGS='/i2c@ff180000/pmic@20/regulators/'
if any(u32(kn[REGS+'DCDC_REG4'].get(prop)) != 3000000
       for prop in ['regulator-min-microvolt','regulator-max-microvolt']):
    raise SystemExit('GRC802: stale/unsafe DTB; rebuild or stage corrected DCDC_REG4=3.0V before packing')
# The verified UDT binding uses the existing SARADC1 mux driver. Older frozen
# images used a polling four-channel node; retain packaging compatibility for
# those explicitly untested images while rejecting the original interrupt-only ADC.
joy = kn.get('/odroidgo3-joypad')
if joy is not None and joy.get('compatible') == b'odroidgo3-joypad\0':
    for prop, pin in [('amux-a-gpios', 16), ('amux-b-gpios', 15), ('amux-en-gpios', 11)]:
        spec = joy.get(prop)
        if spec is None or len(spec) != 12 or kp.get(u32(spec)) != '/pinctrl/gpio2@ff260000' or u32(spec, 1) != pin or u32(spec, 2) != 1:
            raise SystemExit('GRC802: stock UDT GPIO2_C0/B7/B3 mux wiring is required')
    channel = joy.get('io-channels')
    if channel is None or len(channel) != 8 or kp.get(u32(channel)) != '/saradc@ff288000' or u32(channel, 1) != 1:
        raise SystemExit('GRC802: stock UDT SARADC1 input is required')
    if joy.get('amux-channel-mapping') != struct.pack('>4I', 2, 3, 1, 0):
        raise SystemExit('GRC802: stock UDT axis channel order is required')
elif '/grc802-joystick' not in kn or kn['/grc802-joystick'].get('compatible') != b'play_joystick\0':
    raise SystemExit('GRC802: a supported polling/mux input binding is required')
if len(kn['/backlight'].get('brightness-levels')) != 256*4:
    raise SystemExit('GRC802: stock 256-entry backlight table is required')
bn[PANEL].set('compatible', kn[PANEL].get('compatible'))
# These are physical rails, addressed by PMIC child name instead of source labels.
# CPU/logic OPP policy and DDR training remain those of the common U-Boot base.
for name in ['DCDC_REG4']+['LDO_REG'+str(i) for i in range(1,10)]:
    path=REGS+name
    if path not in bn:
        child=Node(name); bn[REGS.rstrip('/')].children.append(child);bn[path]=child
    src,dst=kn[path],bn[path]
    for prop in ['regulator-name','regulator-min-microvolt','regulator-max-microvolt',
                 'regulator-always-on','regulator-boot-on']:
        value=src.get(prop)
        if value is not None:dst.set(prop,value)
        else:dst.delete(prop)
for prop in ['regulator-min-microvolt','regulator-max-microvolt','regulator-name']:
    bn['/vccsys'].set(prop,kn['/vccsys'].get(prop))
# GPIO2_A4 panel enable is handled by the common transplant. Backlight is PWM1,
# 25us period, with the full 256-entry table and in-range stock default 200.
path=kp[u32(kn['/backlight'].get('pwms'))]
reverse={v:k for k,v in bp.items()}
if path not in reverse:
    ph=max(bp)+1;bn[path].set('phandle',struct.pack('>I',ph));reverse[path]=ph
pwms=kn['/backlight'].get('pwms')
bn['/backlight'].set('pwms',struct.pack('>I',reverse[path])+pwms[4:])
for prop in ['brightness-levels','default-brightness-level']:
    bn['/backlight'].set(prop,kn['/backlight'].get(prop))
save(output,br,reserve,cpu)
