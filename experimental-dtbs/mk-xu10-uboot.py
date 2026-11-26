#!/usr/bin/env python3
"""MagicX XU10 loader: its main rail is 3.0 V and its backlight rail 2.8 V.

The common script copies the panel, its enable line and LDO4/LDO8. This adds
DCDC4 (3.0 V, not the R36S 3.3 V) and LDO7 (2.8 V, on with the screen).
"""
from pathlib import Path
import runpy,struct,sys
if len(sys.argv)!=4:
    raise SystemExit('usage: mk-xu10-uboot.py BASE_UBOOT KERNEL_DTB OUTPUT')
api=runpy.run_path(str(Path(__file__).with_name('mk-uboot-dtb.py')))
api['main']()  # Explicitly generate OUTPUT before the profile-specific edits.
load,save,index,u32=(api[name]for name in ('load','save','index','u32'))
REGS=api['REGS']
kroot,_,_=load(sys.argv[2])
knodes,_=index(kroot)
root,reserve,cpu=load(sys.argv[3])
nodes,_=index(root)
want={'DCDC_REG4':3000000,'LDO_REG4':3000000,'LDO_REG7':2800000,'LDO_REG8':3000000}
for name,uv in want.items():
    value=struct.pack('>I',uv)
    for prop in ('regulator-min-microvolt','regulator-max-microvolt'):
        if knodes[REGS+name].get(prop)!=value:
            raise SystemExit('XU10: kernel tree has %s at another voltage than %d uV'%(name,uv))
        nodes[REGS+name].set(prop,value)
    # No inherited suspend voltage may bring the R36S value back either.
    for node in nodes[REGS+name].children:
        if node.name=='regulator-state-mem' and node.get('regulator-suspend-microvolt') is not None:
            node.set('regulator-suspend-microvolt',value)
for prop in ('regulator-always-on','regulator-boot-on'):
    nodes[REGS+'LDO_REG7'].set(prop,b'')
if nodes[api['PANEL']].get('enable-gpios') is None:
    raise SystemExit('XU10: loader panel has no enable line')
save(sys.argv[3],root,reserve,cpu)
