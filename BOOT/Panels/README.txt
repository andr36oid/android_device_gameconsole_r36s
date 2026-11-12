SCREEN (PANEL) FILES
====================

Each folder here holds the files for one screen:
  rk3326-r36s-android.dtb   the device tree Android boots with
  rg351mp-kernel.dtb        the panel setup U-Boot uses for the boot logo
  rg351v-kernel.dtb         and the charge screen, six copies of the same
  rg351p-kernel.dtb         file (U-Boot picks the name by board revision,
  rg351mp-uboot.dtb         older U-Boots read the -kernel names, the
  rg351v-uboot.dtb          andr36oid U-Boot the -uboot names)
  rg351p-uboot.dtb
  pictures.txt             the name of its boot/charge picture set in Pictures/

Pictures are stored once per screen size under BOOT/Pictures, including
the separate 720x720 set for R36S-Plus.

The top of this partition holds a copy of Panel4. To switch, put the SD
card in a computer, back up rk3326-r36s-android.dtb and the six rg351*.dtb
files from the top of the partition, and copy all files from one folder
here over them. Then read pictures.txt in that folder and copy all BMPs
from BOOT/Pictures/<the name in pictures.txt>/ to the top of BOOT too.
Copying only the profile folder leaves the previous boot/charge pictures.
The accompanying SD flasher performs both copies when selecting a profile.

  Panel0     genuine R36S, Panel 0
  Panel1     genuine R36S, Panel 1
  Panel2     genuine R36S, Panel 2
  Panel3     genuine R36S, Panel 3
  Panel4     genuine R36S, Panel 4 (the default)
  Panel5     R36S board wiring with the "Panel 5" screen - see warning
  Panel6     R36S board wiring with the "Panel 6" screen - see warning
  R36S-Plus  R36S Plus (720x720 screen)

*** WARNING: SOY SAUCE BOARDS (board print Y3506_V03 / V04 / V05) ***
*** DO NOT USE Panel5 OR Panel6 ON A SOY SAUCE BOARD.              ***

Panel5 and Panel6 have the right screen for many Soy Sauce consoles, but
the rest of the files describe the genuine R36S board. On a Soy Sauce
board that puts 3.3 V (3.0 V while the logo shows) on a power rail that
should be 1.1 V, and the buttons, volume keys and charging detection are
on the wrong pins. Soy Sauce owners: use a Soy-* folder in ../Experimental
instead (see ../Experimental/README.txt), even though those are untested.

Not sure which board you have? Open the back and read the print on the
board, or ask where you bought it, before copying Panel5 or Panel6.

Other clones (G80, K36, HG36, R36 Ultra, R36 Max, XF35H and more) have
their own untested files in ../Experimental.
