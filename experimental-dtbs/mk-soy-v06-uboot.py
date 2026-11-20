#!/usr/bin/env python3
"""Soy V06 2604 loader: its LCD rail must never inherit 3.3 V."""
from pathlib import Path
import runpy,struct,sys
if len(sys.argv)!=4:
    raise SystemExit('usage: mk-soy-v06-uboot.py BASE_UBOOT KERNEL_DTB OUTPUT')
api=runpy.run_path(str(Path(__file__).with_name('mk-uboot-dtb.py')))
api['main']()  # Explicitly generate OUTPUT before the profile-specific edits.
load,save,index=(api[name]for name in ('load','save','index'))
root,reserve,cpu=load(sys.argv[3])
nodes,_=index(root)
rail=nodes[api['REGS']+'LDO_REG8']
expected=struct.pack('>I',1800000)
for prop in ('regulator-min-microvolt','regulator-max-microvolt'):
    if rail.get(prop)!=expected:raise SystemExit('V06 loader LCD rail is not 1.8 V')
# No inherited suspend voltage may restore the old panel's 3.3 V either.
for node in rail.children:
    if node.name=='regulator-state-mem':node.set('regulator-suspend-microvolt',expected)
save(sys.argv[3],root,reserve,cpu)
