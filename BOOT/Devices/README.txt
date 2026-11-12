OTHER CONSOLES
==============

The same andr36oid image runs on these consoles too. Each folder holds the
files for one of them:
  rk3326-r36s-android.dtb   the device tree Android boots with
  rg351*-uboot.dtb, rg351*-kernel.dtb
                            the screen setup U-Boot uses for the boot logo,
                            the same file under the six names U-Boot looks for
  pictures.txt             the name of its boot/charge picture set in Pictures/
  boot.ini-android          the Android boot script with this console's screen
                            settings (orientation, density)

The andr36oid SD card flasher copies them for you when you pick the console.
By hand: copy all files of the folder to the top of the BOOT partition,
replacing the ones there. Then read its pictures.txt and copy all BMPs
from BOOT/Pictures/<that name>/ to the top of BOOT too. Copying only the
profile folder leaves the previous boot/charge pictures.
Keep a copy of the files you replace so you can go back.

R46H  1024x768 screen
R50S  480x854 screen, mounted sideways
D-28S Diium D-28S, 480x640 screen, mounted sideways
G350  BatleXP G350, 640x480 screen (not tested on the console yet)
EE-G80-Panel8
      G80C / G80CA / G80D with panel 8, and R36S V12 clones wired like the G80
      (try this one first on a V12), 640x480 screen. Was in Experimental until
      it was proven on the G80C.

OkRoll-Clone
      EXPERIMENTAL: mystery RK3326 handheld, ST7703 640x480 panel, four direct
      SARADC stick channels. Stock-DTB-only profile; untested on hardware.
