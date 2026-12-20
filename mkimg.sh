#!/bin/bash
set -euo pipefail

DEVICE=r36s-android
SOURCE_TOP=${ANDR36OID_SOURCE_TOP:-$(cd ../../.. && pwd)}
OUTDIR=${ANDROID_PRODUCT_OUT:="../../../out/target/product/r36s"}
# The name's date and time are system's build time (ro.build.date.utc), which Settings >
# About console shows as the build, so the console says which image it runs.
BUILT=$(sed -n 's/^ro.build.date.utc=//p' "$OUTDIR/system/build.prop" 2>/dev/null || true)
BUILT=${BUILT:-$(date -u +%s)}
DATE=$(date -u -d "@$BUILT" +%Y%m%d)
TIME=$(date -u -d "@$BUILT" +%H%M)
IMGNAME=andr36oid-$DATE-$TIME-rk3326.img
# AUTOAPK (p12): the bundled apps, FAT32, right after system. The first start moves it
# behind userdata, the start after the apps are installed gives it to userdata
# (common/firstresize). The image ends with it. Starts on a 1 MiB boundary (2784 * 2048,
# the first one after system's end at 5701008s) so userdata's f2fs segments line up with
# the card's erase blocks; the 1425 sectors in between stay empty.
AUTOAPK_START=5701632
AUTOAPK_SECTORS=4194304    # 2 GiB
AUTOAPK_END=$((AUTOAPK_START + AUTOAPK_SECTORS - 1))
# + 8 MiB: the two placeholders and the backup GPT
IMG_SECTORS=$((AUTOAPK_END + 1 + 16384))
# System keeps its existing EROFS default. Vendor compression is an independent
# opt-in until qualified on hardware; both fstabs already accept either format.
SYSTEM_FS=${ANDR36OID_SYSTEM_FS:-erofs}
case $SYSTEM_FS in erofs | ext4) ;; *) echo "ANDR36OID_SYSTEM_FS must be erofs or ext4"; exit 1 ;; esac
VENDOR_FS=${ANDR36OID_VENDOR_FS:-ext4}
case $VENDOR_FS in erofs | ext4) ;; *) echo "ANDR36OID_VENDOR_FS must be erofs or ext4"; exit 1 ;; esac
PICTURE_FORMAT=${ANDR36OID_PICTURE_FORMAT:-raw}
case $PICTURE_FORMAT in raw | rle8) ;; *) echo "ANDR36OID_PICTURE_FORMAT must be raw or rle8"; exit 1 ;; esac
# The U-Boot we ship (2017.09, show_bmp) only draws 24-bit pictures: an 8-bit one, RLE8 or
# not, leaves the splash and the charging screen black. Seen on an R36 Ultra with a build
# made this way. rle8 stays refused until a bootloader that draws it is shipped and tested.
if [ "$PICTURE_FORMAT" = rle8 ] && [ "${ANDR36OID_PICTURE_RLE8_BOOTLOADER_TESTED:-0}" != 1 ]; then
    echo "ANDR36OID_PICTURE_FORMAT=rle8: the shipped U-Boot shows these pictures as a black screen; use raw"
    exit 1
fi
# The picture compressor needs Pillow, which the Android build's own Python
# does not carry. Find an interpreter that has it before any long step runs.
PICTURE_PYTHON=
if [ "$PICTURE_FORMAT" = rle8 ]; then
    for candidate in "${ANDR36OID_PICTURE_PYTHON:-}" /usr/bin/python3 python3; do
        [ -n "$candidate" ] || continue
        if "$candidate" -c 'from PIL import Image, ImageChops, ImageStat' 2>/dev/null; then
            PICTURE_PYTHON=$candidate
            break
        fi
    done
    [ -n "$PICTURE_PYTHON" ] || { echo "ANDR36OID_PICTURE_FORMAT=rle8 needs a python3 with Pillow (set ANDR36OID_PICTURE_PYTHON)"; exit 1; }
fi
RAMDISK_COMPRESSION=${ANDR36OID_RAMDISK_COMPRESSION:-existing}
case $RAMDISK_COMPRESSION in existing | gzip9) ;; *) echo "ANDR36OID_RAMDISK_COMPRESSION must be existing or gzip9"; exit 1 ;; esac
USERDATA_COMPRESSION=${ANDR36OID_USERDATA_COMPRESSION:-off}
case $USERDATA_COMPRESSION in off | lz4) ;; *) echo "ANDR36OID_USERDATA_COMPRESSION must be off or lz4"; exit 1 ;; esac
TMPDIR=$(mktemp -d)
# A build that stops (error, Ctrl-C, kill) leaves no half-made 3 GB image behind.
# Only the one this run made, and never once it is finished. Full path: the
# script changes into other folders later.
IMGPATH=$PWD/$IMGNAME
IMG_STARTED=0
IMG_DONE=0
cleanup() {
    rm -rf "$TMPDIR"
    if [ "$IMG_STARTED" = 1 ] && [ "$IMG_DONE" = 0 ]; then
        rm -f "$IMGPATH"
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [ "$(id -u)" != 0 ]; then
    echo "Must be root to run script!"
    exit 1
fi

if [ -f "$IMGNAME" ]; then
    echo "File $IMGNAME already exists!"
    exit 1
fi

# Any file that doesn't make it onto BOOT stops the build: an image without Image,
# ramdisk.uimg or a DTB boots nowhere, and nobody would notice before a user does.
die() {
    echo "mkimg: $*" >&2
    exit 1
}
need_cp() { # need_cp <from> <to>
    cp "$1" "$2" || die "could not copy $1 to $2"
}

resolve_erofs_tools() {
    # MKFS_EROFS/FSCK_EROFS, else our 1.8 copy, else PATH (often Ubuntu's 1.7.1)
    for t in mkfs fsck; do
        v=$(echo "$t" | tr a-z A-Z)_EROFS
        if [ -z "${!v:-}" ]; then
            if [ -x "/andr36oid/tooling/erofs-utils/$t.erofs" ]; then
                printf -v "$v" %s "/andr36oid/tooling/erofs-utils/$t.erofs"
            else
                printf -v "$v" %s "$t.erofs"
            fi
        fi
    done
    "$MKFS_EROFS" --version 2>/dev/null | grep -Eq 'erofs-utils\) (1\.([89]|[1-9][0-9])|[2-9])' ||
        die "$MKFS_EROFS is not erofs-utils 1.8 or newer"
}
to_erofs() { # to_erofs <raw-ext4-in> <erofs-out> <label>
    resolve_erofs_tools
    TMPDIR=$TMPDIR MKFS_EROFS=$MKFS_EROFS FSCK_EROFS=$FSCK_EROFS \
        erofs/ext4-to-erofs.sh "$1" "$2" || die "could not make the EROFS $3"
    # Only lz4 with 0padding (incompat bit 0x1): the kernel's 5.4 erofs refuses
    # anything else, and the console would not start
    incompat=$(od -An -tu4 -j $((1024 + 80)) -N4 "$2" | tr -d ' ')
    [ "$incompat" -le 1 ] || die "the EROFS $3 uses features the kernel can't read ($incompat)"
}

echo "Copying over kernel files"
KERNEL_IMAGE_SRC="$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/Image"
[ -f "$KERNEL_IMAGE_SRC" ] || die "missing raw kernel build artifact"
F2FS_COMPRESSION=none
if [ -n "${ANDR36OID_KERNEL_SET:-}" ]; then
    python3 "$SOURCE_TOP/device/gameconsole/r36s/tools/check-userdata-compression.py" \
        "$ANDR36OID_KERNEL_SET" --selected-image "$KERNEL_IMAGE_SRC" || die "kernel-set compression capability check failed"
    F2FS_COMPRESSION=lz4
fi
# System default properties are written to etc/prop.default, not build.prop.
BUILT_USERDATA_COMPRESSION=$(cat "$OUTDIR/system/etc/prop.default" "$OUTDIR/system/build.prop" 2>/dev/null |
    sed -n 's/^ro.andr36oid.userdata_compression=//p' | head -n 1)
if [ "$USERDATA_COMPRESSION" = lz4 ]; then
    [ "$F2FS_COMPRESSION" = lz4 ] || die "compressed userdata requires ANDR36OID_KERNEL_SET for EVERY image-set kernel"
    [ "$BUILT_USERDATA_COMPRESSION" = lz4 ] || die "rebuild userspace with ANDR36OID_USERDATA_COMPRESSION=lz4"
else
    [ -z "$BUILT_USERDATA_COMPRESSION" ] || die "userspace requests compressed userdata but the packing switch is off"
fi
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-$DEVICE-panel0.dtb" BOOT/Panels/Panel0/rk3326-r36s-android.dtb
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-$DEVICE-panel1.dtb" BOOT/Panels/Panel1/rk3326-r36s-android.dtb
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-$DEVICE-panel2.dtb" BOOT/Panels/Panel2/rk3326-r36s-android.dtb
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-$DEVICE-panel3.dtb" BOOT/Panels/Panel3/rk3326-r36s-android.dtb
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-$DEVICE-panel4.dtb" BOOT/Panels/Panel4/rk3326-r36s-android.dtb
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-$DEVICE-panel5.dtb" BOOT/Panels/Panel5/rk3326-r36s-android.dtb
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-$DEVICE-panel6.dtb" BOOT/Panels/Panel6/rk3326-r36s-android.dtb
# Keep the stock-like C12 Panel 6 loader until a genuine Panel 6 hardware test.
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-$DEVICE-panel4.dtb" BOOT/rk3326-r36s-android.dtb
need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36splus-android.dtb" BOOT/Panels/R36S-Plus/rk3326-r36s-android.dtb
# Experimental clone DTBs, one folder per board, see BOOT/Experimental/README.txt
# (a failed copy inside the loop ends the pipeline with an error: set -e + pipefail)
# GRC802 is available only in kernels that actually build its DTB. Keep the
# legacy 4.19 rollback image free of a stale 5.10-only profile.
HAVE_GRC802=no
[ ! -f "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36s-clone-grc802.dtb" ] || HAVE_GRC802=yes
HAVE_R36TMAX=no
[ ! -f "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36s-clone-r36tmax.dtb" ] || HAVE_R36TMAX=yes
HAVE_RGB10MAX2=no
[ ! -f "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36s-clone-rgb10max2.dtb" ] || HAVE_RGB10MAX2=yes
grep -v '^#' experimental-dtbs/list.txt | while read -r name folder _; do
    [ -n "$name" ] || continue
    if [ "$name" = grc802 ] && [ "$HAVE_GRC802" != yes ]; then continue; fi
    if [ "$name" = r36tmax ] && [ "$HAVE_R36TMAX" != yes ]; then continue; fi
    if [ "$name" = rgb10max2 ] && [ "$HAVE_RGB10MAX2" != yes ]; then continue; fi
    if [ "$name" = okroll-mux ] && [ ! -f "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36s-clone-okroll-mux.dtb" ]; then continue; fi
    # The XU10 tree needs a kernel that knows its stick wiring; older kernel sets have none.
    if [ "$name" = xu10 ] && [ ! -f "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36s-clone-xu10.dtb" ]; then continue; fi
    mkdir -p "BOOT/$folder"
    need_cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36s-clone-$name.dtb" "BOOT/$folder/rk3326-r36s-android.dtb"
    if [ "$name" = r36tmax ]; then
        # Same panel as the R36 Max, including the eMMC loader.
        need_cp BOOT/Experimental/R36-Max/rg351mp-kernel.dtb "BOOT/$folder/rg351mp-kernel.dtb"
    fi
    if [ "$name" = soysauce-v06-2604 ]; then
        # New LCD rail: never borrow the older Soy loader's 3.3 V LDO8.
        python3 experimental-dtbs/mk-soy-v06-uboot.py BOOT/uboot-dtb "BOOT/$folder/rk3326-r36s-android.dtb" "BOOT/$folder/rg351mp-kernel.dtb"
    fi
    if [ "$name" = xu10 ]; then
        # 3.0 V main rail and 2.8 V backlight rail: never the R36S loader voltages.
        python3 experimental-dtbs/mk-xu10-uboot.py BOOT/uboot-dtb "BOOT/$folder/rk3326-r36s-android.dtb" "BOOT/$folder/rg351mp-kernel.dtb"
    fi
    if [ "$name" = rgb10max2 ]; then
        python3 experimental-dtbs/mk-rgb10max2-uboot.py BOOT/Devices/R50S/rg351p-uboot.dtb \
            "BOOT/$folder/rk3326-r36s-android.dtb" "BOOT/$folder/rg351mp-kernel.dtb"
    fi
    if [ "$name" = grc802 ]; then
        python3 experimental-dtbs/mk-grc802-uboot.py BOOT/uboot-dtb "BOOT/$folder/rk3326-r36s-android.dtb" "BOOT/$folder/rg351mp-kernel.dtb"
        sed 's|^setenv android2 "|setenv android2 "androidboot.lcd_density=304 |' BOOT/boot.ini-android > "BOOT/$folder/boot.ini-android"
        cp "BOOT/$folder/boot.ini-android" "BOOT/$folder/boot.ini"
    fi
done

# Frozen shipped GPT: BOOT 256 MiB, vendor 160 MiB. Convert the vendor
# filesystem before checking its size; never borrow space from BOOT.
VENDOR_SRC="$OUTDIR/vendor.img"
VENDOR_RAW="$TMPDIR/vendor.raw.img"
if [ ! -f "$VENDOR_SRC" ]; then
    echo "Vendor image not found at $VENDOR_SRC (mka vendorimage builds it)"
    exit 1
fi
if file "$VENDOR_SRC" | grep -qi "Android sparse image"; then
    simg2img "$VENDOR_SRC" "$VENDOR_RAW"
else
    cp "$VENDOR_SRC" "$VENDOR_RAW"
fi
if [ "$VENDOR_FS" = erofs ]; then
    EROFS_AUTHORITATIVE=1 to_erofs "$VENDOR_RAW" "$TMPDIR/vendor.erofs" vendor
    mv "$TMPDIR/vendor.erofs" "$VENDOR_RAW"
fi
VENDOR_END=884735
VENDOR_START=557056
VENDOR_CAPACITY=$(((VENDOR_END - VENDOR_START + 1) * 512))
VENDOR_BYTES=$(stat -c %s "$VENDOR_RAW")
[ "$VENDOR_BYTES" -le "$VENDOR_CAPACITY" ] ||
    die "vendor image is $VENDOR_BYTES bytes; frozen vendor partition holds $VENDOR_CAPACITY (BOOT cannot shrink)"
echo "vendor_fs=$VENDOR_FS bytes=$VENDOR_BYTES partition_slack=$((VENDOR_CAPACITY - VENDOR_BYTES))"

echo "Creating image file $IMGNAME..."
IMG_STARTED=1
truncate -s $((IMG_SECTORS * 512)) "$IMGNAME"
# Flush only the image: a bare sync waits for every filesystem on the build host
sync "$IMGNAME"

# On the first start Android adds userdata (p6) and EASYROMS (p7) from 5701632s on
# (common/firstresize). Cards set up by the older resizer have them under the same
# numbers, which parted gave out lowest-free-first; numbers 6 and 7 are held by
# placeholders while vendor, metadata, misc and cache are created, and freed again.
# The old BOOT partition's second half is where vendor and the rest now live.
echo "Creating partitions (GPT) on $IMGNAME..."
parted -s "$IMGNAME" mktable gpt
parted -s "$IMGNAME" mkpart BOOT fat32 32768s $((VENDOR_START - 1))s
parted -s "$IMGNAME" mkpart system ext4 1081344s 5701008s
parted -s "$IMGNAME" mkpart idbloader 64s 16383s
parted -s "$IMGNAME" mkpart uboot 16384s 24575s
parted -s "$IMGNAME" mkpart trust 24576s 32767s
parted -s "$IMGNAME" mkpart placeholder6 5701009s 5701016s
parted -s "$IMGNAME" mkpart placeholder7 5701017s 5701024s
parted -s "$IMGNAME" mkpart vendor ext4 ${VENDOR_START}s ${VENDOR_END}s
parted -s "$IMGNAME" mkpart metadata ext4 884736s 917503s
parted -s "$IMGNAME" mkpart misc 917504s 925695s
parted -s "$IMGNAME" mkpart cache ext4 925696s 1081343s
parted -s "$IMGNAME" mkpart AUTOAPK fat32 ${AUTOAPK_START}s ${AUTOAPK_END}s
parted -s "$IMGNAME" rm 7
parted -s "$IMGNAME" rm 6
# Windows offers to format every partition it can't read (about ten "format disk?"
# popups): GPT bit 63 asks it not to give them a drive letter. Linux, U-Boot and
# Android ignore the bit, and Disk Management can still give one a letter by hand.
for n in 2 3 4 5 8 9 10 11; do
    parted -s "$IMGNAME" set "$n" no_automount on
done

BOOTLOADER_FLAVOUR=${ANDR36OID_BOOTLOADER_FLAVOUR:-classic}
case "$BOOTLOADER_FLAVOUR" in
    classic)
        BOOTLOADER_UBOOT="$SOURCE_TOP/device/gameconsole/common/bootloader/classic/uboot.img"
        python3 - "$BOOTLOADER_UBOOT" \
            "$SOURCE_TOP/device/gameconsole/common/bootloader/classic/manifest.json" \
            bootloader/idbloader.img bootloader/trust.img <<'PY_CLASSIC' || die "classic bootloader check failed"
import hashlib, json, sys
from pathlib import Path
uboot, record, idb, trust = map(Path, sys.argv[1:])
manifest = json.loads(record.read_text())
assert manifest['format'] == 1 and manifest['flavour'] == 'classic'
assert uboot.stat().st_size == 4194304
for path, expected in [(uboot, manifest['files']['uboot.img']),
                       (idb, manifest['unchanged_vendor']['idbloader.img']),
                       (trust, manifest['unchanged_vendor']['trust.img'])]:
    assert path.stat().st_size == expected['bytes']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected['sha256'], path
PY_CLASSIC
        ;;
    vendor) BOOTLOADER_UBOOT=bootloader/uboot.img ;;
    *) die "ANDR36OID_BOOTLOADER_FLAVOUR must be classic or vendor" ;;
esac
# The vendor first stage is byte-identical to C11; trust is its BL31 without OP-TEE. Only U-Boot
# proper changes, in its existing four-copy container.
dd if="$BOOTLOADER_UBOOT" of="$IMGNAME" conv=fsync,notrunc bs=512 seek=16384
dd if=bootloader/idbloader.img of="$IMGNAME" conv=fsync,notrunc bs=512 seek=64
dd if=bootloader/trust.img of="$IMGNAME" conv=fsync,notrunc bs=512 seek=24576

echo "Partition table:"
parted -s "$IMGNAME" unit s print
sync "$IMGNAME"

p1_start=$(parted -s "$IMGNAME" unit s print | awk '/^ *1[[:space:]]/{gsub(/s/,"",$2); print $2}')
p1_end=$(parted -s "$IMGNAME" unit s print | awk '/^ *1[[:space:]]/{gsub(/s/,"",$3); print $3}')
p2_start=$(parted -s "$IMGNAME" unit s print | awk '/^ *2[[:space:]]/{gsub(/s/,"",$2); print $2}')
p2_end=$(parted -s "$IMGNAME" unit s print | awk '/^ *2[[:space:]]/{gsub(/s/,"",$3); print $3}')

if [ -z "$p1_start" ] || [ -z "$p2_start" ]; then
    echo "Failed to read partition start sectors."
    exit 1
fi

p1_sectors=$((p1_end - p1_start + 1))
p2_sectors=$((p2_end - p2_start + 1))

echo "p1 start: $p1_start sectors ($p1_sectors), p2 start: $p2_start sectors ($p2_sectors)"

BOOT_IMG="$TMPDIR/boot.img"
echo "Creating BOOT filesystem image ($p1_sectors sectors)..."
dd if=/dev/zero of="$BOOT_IMG" bs=512 count="$p1_sectors" status=none

if command -v mkfs.fat >/dev/null 2>&1; then
    MKFS_FAT=mkfs.fat
elif command -v mkfs.vfat >/dev/null 2>&1; then
    MKFS_FAT=mkfs.vfat
elif command -v mkdosfs >/dev/null 2>&1; then
    MKFS_FAT=mkdosfs
else
    echo "No FAT mkfs tool found (mkfs.fat|mkfs.vfat|mkdosfs)."
    exit 1
fi
$MKFS_FAT -F 32 -n BOOT "$BOOT_IMG"

BOOT_TMP="$TMPDIR/BOOT_COPY"
mkdir -p "$BOOT_TMP"
cp -a BOOT/* "$BOOT_TMP"/ || die "could not copy BOOT/ to $BOOT_TMP"
if [ "$HAVE_RGB10MAX2" != yes ]; then
    # A previous build in the same tree may have populated the folder.
    if [ -d "$BOOT_TMP/Experimental/RGB10-Max-2" ]; then
        mv "$BOOT_TMP/Experimental/RGB10-Max-2" "$TMPDIR/unused-rgb10max2"
    fi
    sed -i '\@^Experimental/RGB10-Max-2|@d' "$BOOT_TMP/andr36oid-profiles.txt"
fi
if [ "$HAVE_R36TMAX" != yes ]; then
    # A previous build in the same tree may have populated the folder.
    if [ -d "$BOOT_TMP/Experimental/R36T-Max" ]; then
        mv "$BOOT_TMP/Experimental/R36T-Max" "$TMPDIR/unused-r36tmax"
    fi
    sed -i '\@^Experimental/R36T-Max|@d' "$BOOT_TMP/andr36oid-profiles.txt"
fi
if [ "$HAVE_GRC802" != yes ]; then
    rm -rf "$BOOT_TMP/Experimental/R36-Ultra-X"
    sed -i '\|^Experimental/R36-Ultra-X|d' "$BOOT_TMP/andr36oid-profiles.txt"
fi
# The mux alternative is a new 5.10 candidate; older/prebuilt kernels may omit it.
if [ ! -f "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36s-clone-okroll-mux.dtb" ]; then
    rm -rf "$BOOT_TMP/Experimental/OkRoll-Mux"
    sed -i '\|^Experimental/OkRoll-Mux|d' "$BOOT_TMP/andr36oid-profiles.txt"
fi
if [ ! -f "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/rk3326-r36s-clone-xu10.dtb" ]; then
    rm -rf "$BOOT_TMP/Experimental/MagicX-XU10"
    sed -i '\|^Experimental/MagicX-XU10|d' "$BOOT_TMP/andr36oid-profiles.txt"
fi
# Release images carry instructions only; local test hotfixes must not ship.
rm -rf "$BOOT_TMP/hotfix"
mkdir -p "$BOOT_TMP/hotfix"
need_cp BOOT/hotfix/README.txt "$BOOT_TMP/hotfix/README.txt"
# BOOT/make-report.txt comes along: the first start saves a problem report to
# BOOT/andr36oid-reports and deletes the file, so anyone with a problem after
# flashing has a report ready to send. Its text is the report's note.
# The card starts Android right away, the first start sets up the partitions itself.
# boot.ini-android stays too, for older tools that copy it over boot.ini.
cp BOOT/boot.ini-android "$BOOT_TMP/boot.ini"

# Other consoles on the same image (BOOT/Devices): the flasher copies the chosen
# folder's files to the BOOT root under the fixed names every U-Boot looks for.
# Consoles whose screen needs other settings get their own Android boot script,
# made from the main one so the two never drift apart; init.rk30board.rc turns the
# androidboot values into the display properties.
device_profile() {  # <folder> <dtb name> <extra kernel arguments>
    cp "$OUTDIR/obj/KERNEL_OBJ/arch/arm64/boot/dts/rockchip/$2" "$BOOT_TMP/Devices/$1/rk3326-r36s-android.dtb"
    cp "$BOOT_TMP/Devices/$1/logo.bmp" "$BOOT_TMP/Devices/$1/logo_kernel.bmp"
    sed "s|^setenv android2 \"|setenv android2 \"$3 |" BOOT/boot.ini-android > "$BOOT_TMP/Devices/$1/boot.ini-android"
    grep -q "^setenv android2 \"$3 " "$BOOT_TMP/Devices/$1/boot.ini-android"
    cp "$BOOT_TMP/Devices/$1/boot.ini-android" "$BOOT_TMP/Devices/$1/boot.ini"
}
# R46H: 1024x768 at 304 dpi
device_profile R46H rk3326-r46h-android.dtb "androidboot.lcd_density=304"
# R45H: the same 1024x768 board as R46H with the HL-R45H / HL-R36H ProMax panel
# (elida,kd35t133). Untested by andr36oid - flagged experimental in the profile list.
device_profile R45H rk3326-r45h-android.dtb "androidboot.lcd_density=304"
# R50S: the 480x854 panel is mounted sideways
device_profile R50S rk3326-r50s-android.dtb "androidboot.sf_orientation=ORIENTATION_270 fbcon=rotate:3"
if [ "$HAVE_RGB10MAX2" = yes ]; then
    # Same sideways 480x854 panel, including SurfaceFlinger and fbcon.
    cp "$BOOT_TMP/Devices/R50S/boot.ini" "$BOOT_TMP/Devices/R50S/boot.ini-android" \
        "$BOOT_TMP/Experimental/RGB10-Max-2/"
fi
# Diium D-28S: an EE clone whose 480x640 panel is mounted sideways
device_profile D-28S rk3326-r36s-clone-d28s.dtb "androidboot.sf_orientation=ORIENTATION_270 fbcon=rotate:3"
# BatleXP G350: the R36S board with another 640x480 panel, nothing to change for Android
device_profile G350 rk3326-g350-android.dtb ""

# First-stage ramdisk. This U-Boot only takes legacy uImage ramdisks, so it is
# wrapped with mkimage. ramdisk.uimg has Magisk baked in; ramdisk-stock.uimg is
# the plain one, rename it to ramdisk.uimg if Magisk ever breaks the boot.
RAMDISK_SRC="$OUTDIR/ramdisk.img"
if [ ! -f "$RAMDISK_SRC" ]; then
    echo "Ramdisk not found at $RAMDISK_SRC (mka bootimage builds it)"
    exit 1
fi
# u-boot-tools if installed, else the one the Lineage tree ships
MKIMAGE=$(command -v mkimage || echo ../../../prebuilts/tools-lineage/linux-x86/bin/mkimage)
if [ ! -x "$MKIMAGE" ]; then
    echo "mkimage not found. Install u-boot-tools."
    exit 1
fi
"$MKIMAGE" -A arm64 -O linux -T ramdisk -C none -n "andr36oid stock ramdisk" \
    -d "$RAMDISK_SRC" "$BOOT_TMP/ramdisk-stock.uimg" >/dev/null
# Recovery: the recovery ramdisk, started with Android's kernel (boot.ini)
[ -f "$OUTDIR/ramdisk-recovery.img" ] || { echo "No recovery ramdisk at $OUTDIR/ramdisk-recovery.img"; exit 1; }
"$MKIMAGE" -A arm64 -O linux -T ramdisk -C none -n "andr36oid recovery" \
    -d "$OUTDIR/ramdisk-recovery.img" "$BOOT_TMP/ramdisk-recovery.uimg" >/dev/null
MAGISK_APK=../common/magisk/Magisk.apk
if [ -f "$MAGISK_APK" ] && [ "$(head -c 2 "$MAGISK_APK")" = "PK" ]; then
    bash ../common/magisk/inject_magisk.sh --ramdisk "$RAMDISK_SRC" \
        --apk "$MAGISK_APK" --out "$TMPDIR/ramdisk-magisk.cpio.gz"
    "$MKIMAGE" -A arm64 -O linux -T ramdisk -C none -n "andr36oid ramdisk (Magisk)" \
        -d "$TMPDIR/ramdisk-magisk.cpio.gz" "$BOOT_TMP/ramdisk.uimg" >/dev/null
else
    echo "No Magisk APK (or only an LFS pointer), the ramdisk has no root"
    cp "$BOOT_TMP/ramdisk-stock.uimg" "$BOOT_TMP/ramdisk.uimg"
fi
if [ "$RAMDISK_COMPRESSION" = gzip9 ]; then
    python3 "$SOURCE_TOP/device/gameconsole/r36s/tools/repack-ramdisks.py" "$BOOT_TMP" \
        --report "$OUTDIR/boot-ramdisk-compression.json" || die "ramdisk compression failed"
fi
# Boot logos with the build's version, the committed ones stay as a fallback
VERSION=$(sed -n 's/^ro.andr36oid.version=//p' "$OUTDIR/system/product/build.prop" 2>/dev/null || true)
if python3 -c 'import PIL' 2>/dev/null; then
    echo "Drawing boot logos for ${VERSION:-an unknown version}"
    python3 BOOT/gen-logo.py --build "$VERSION" -o "$BOOT_TMP/logo.bmp"
    python3 BOOT/gen-logo.py --build "$VERSION" -w 720 -H 720 -o "$BOOT_TMP/Panels/R36S-Plus/logo.bmp"
    python3 BOOT/gen-logo.py --build "$VERSION" -w 1024 -H 768 -o "$BOOT_TMP/Devices/R46H/logo.bmp"
    python3 BOOT/gen-logo.py --build "$VERSION" -w 1024 -H 768 -o "$BOOT_TMP/Devices/R45H/logo.bmp"
    # the R50S panel is 480x854 mounted sideways: drawn landscape, stored turned
    python3 BOOT/gen-logo.py --build "$VERSION" -w 854 -H 480 --turn -o "$BOOT_TMP/Devices/R50S/logo.bmp"
    # Draw separately so the version label also clears U-Boot after rotation.
    python3 BOOT/gen-logo.py --build "$VERSION" -w 640 -H 480 --turn -o "$BOOT_TMP/Devices/D-28S/logo.bmp"
    cp "$BOOT_TMP/logo.bmp" "$BOOT_TMP/Devices/G350/logo.bmp"
else
    echo "Pillow not found, keeping the committed boot logos"
fi
# U-Boot shows logo_kernel.bmp while starting the kernel and hands it over, so the
# screen stays on the logo until Android draws instead of going blank
cp "$BOOT_TMP/logo.bmp" "$BOOT_TMP/logo_kernel.bmp"
cp "$BOOT_TMP/Panels/R36S-Plus/logo.bmp" "$BOOT_TMP/Panels/R36S-Plus/logo_kernel.bmp"
for d in "$BOOT_TMP"/Devices/*; do
    if [ -f "$d/logo.bmp" ]; then cp "$d/logo.bmp" "$d/logo_kernel.bmp"; fi
done
# The experimental boards with a 720x720 screen get the same logo
grep -v '^#' experimental-dtbs/list.txt | while read -r name folder size; do
    if [ "$name" = grc802 ] && [ "$HAVE_GRC802" != yes ]; then continue; fi
    if [ "$name" = r36tmax ] && [ "$HAVE_R36TMAX" != yes ]; then continue; fi
    if [ "$name" = rgb10max2 ] && [ "$HAVE_RGB10MAX2" != yes ]; then continue; fi
    case "$size" in
    720x720) cp "$BOOT_TMP/Panels/R36S-Plus/logo.bmp" "$BOOT_TMP/Panels/R36S-Plus/logo_kernel.bmp" "$BOOT_TMP/$folder/" ;;
    1024x768) cp "$BOOT_TMP/Devices/R46H/logo.bmp" "$BOOT_TMP/Devices/R46H/logo_kernel.bmp" "$BOOT_TMP/$folder/" ;;
    854x480) cp "$BOOT_TMP/Devices/R50S/logo.bmp" "$BOOT_TMP/Devices/R50S/logo_kernel.bmp" "$BOOT_TMP/$folder/" ;;
    esac
done
# The flasher names the profiles from andr36oid-profiles.txt: every folder needs its line
for d in "$BOOT_TMP"/Panels/*/ "$BOOT_TMP"/Devices/*/ "$BOOT_TMP"/Experimental/*/; do
    [ -f "$d/rk3326-r36s-android.dtb" ] || continue
    d=${d%/}
    d=${d#"$BOOT_TMP"/}
    grep -q "^$d|" "$BOOT_TMP/andr36oid-profiles.txt" || die "$d has no line in BOOT/andr36oid-profiles.txt"
done
# Charge screen: U-Boot shows battery_*.bmp from the root while the console is
# off and plugged in. They must match the screen width, so the 720x720 folders
# and the other consoles get their own set. Without Pillow the screen stays black as before.
if python3 -c 'import PIL' 2>/dev/null; then
    python3 BOOT/gen-charge.py -o "$BOOT_TMP"
    python3 BOOT/gen-charge.py -w 720 -H 720 -o "$BOOT_TMP/Panels/R36S-Plus"
    python3 BOOT/gen-charge.py -w 1024 -H 768 -o "$BOOT_TMP/Devices/R46H"
    python3 BOOT/gen-charge.py -w 1024 -H 768 -o "$BOOT_TMP/Devices/R45H"
    python3 BOOT/gen-charge.py -w 854 -H 480 --turn -o "$BOOT_TMP/Devices/R50S"
    for f in "$BOOT_TMP"/battery_*.bmp; do
        python3 -c 'import sys; from PIL import Image; Image.open(sys.argv[1]).rotate(90, expand=True).save(sys.argv[2], format="BMP")' \
            "$f" "$BOOT_TMP/Devices/D-28S/${f##*/}"
    done
    grep -v '^#' experimental-dtbs/list.txt | while read -r name folder size; do
        if [ "$name" = grc802 ] && [ "$HAVE_GRC802" != yes ]; then continue; fi
        if [ "$name" = r36tmax ] && [ "$HAVE_R36TMAX" != yes ]; then continue; fi
        if [ "$name" = rgb10max2 ] && [ "$HAVE_RGB10MAX2" != yes ]; then continue; fi
        case "$size" in
        720x720) cp "$BOOT_TMP"/Panels/R36S-Plus/battery_*.bmp "$BOOT_TMP/$folder/" ;;
        1024x768) cp "$BOOT_TMP"/Devices/R46H/battery_*.bmp "$BOOT_TMP/$folder/" ;;
        854x480) cp "$BOOT_TMP"/Devices/R50S/battery_*.bmp "$BOOT_TMP/$folder/" ;;
        esac
    done
fi
# The generators aren't needed on the card
rm -rf "$BOOT_TMP/gen-logo.py" "$BOOT_TMP/gen-charge.py" "$BOOT_TMP/fonts"
if [ -f "$BOOT_TMP/uboot-dtb" ]; then
    mv "$BOOT_TMP/uboot-dtb" "$BOOT_TMP/rg351mp-kernel.dtb"
fi
# U-Boot picks rg351p-, rg351v- or rg351mp-kernel.dtb by the board's hardware
# revision ADC, and many clones read as rg351v or rg351p. Ours
# (bootloader/build-uboot.sh) reads rg351*-uboot.dtb instead, older ones and the
# U-Boot on the eMMC of some clones the -kernel names. Ship the same file under all
# six names at the top and in every screen folder.
for d in "$BOOT_TMP" "$BOOT_TMP"/Panels/* "$BOOT_TMP"/Devices/* "$BOOT_TMP"/Experimental/*; do
    [ -f "$d/rg351mp-kernel.dtb" ] || continue
    for name in rg351v-kernel rg351p-kernel rg351mp-uboot rg351v-uboot rg351p-uboot; do
        cp "$d/rg351mp-kernel.dtb" "$d/$name.dtb"
    done
done
# Boards that left Experimental keep a copy there, listed as hidden in the profile list:
# flasher v0.3.3 converts EE clone DTBs from Experimental/EE-G80-Panel8, and cards set up
# before the move name that folder in andr36oid-profile.txt.
for d in EE-G80-Panel8; do
    cp -r "$BOOT_TMP/Devices/$d" "$BOOT_TMP/Experimental/$d"
done
# The other consoles' folders (BOOT/Devices) bring their U-Boot file under one
# name. Ship it under all six too: U-Boot asks for the name of whatever board id it
# reads, and with only one name it would load the R36S file from the top of BOOT.
for d in "$BOOT_TMP"/Devices/*; do
    src=$(find "$d" -maxdepth 1 -name 'rg351*-uboot.dtb' | head -n 1)
    [ -n "$src" ] || continue
    for name in rg351mp-kernel rg351v-kernel rg351p-kernel rg351mp-uboot rg351v-uboot rg351p-uboot; do
        [ "$d/$name.dtb" = "$src" ] || cp "$src" "$d/$name.dtb"
    done
done

# A manifest entry without a packaged DTB is offered by the flasher but cannot boot.
# Check the reverse direction too; OkRoll once existed only in the manifest.
while IFS='|' read -r folder _; do
    case "$folder" in '' | \#*) continue ;; esac
    [ -f "$BOOT_TMP/$folder/rk3326-r36s-android.dtb" ] || die "$folder is listed in andr36oid-profiles.txt but has no Android DTB"
    [ -f "$BOOT_TMP/$folder/rg351mp-kernel.dtb" ] || die "$folder is listed in andr36oid-profiles.txt but has no U-Boot panel DTB"
done < "$BOOT_TMP/andr36oid-profiles.txt"

# Pictures are generated above, then packed once per effective screen set. The
# seven ordinary root BMPs stay complete for U-Boot. Profile pointers are for
# the current flasher/updater; all profile DTBs remain ordinary complete files.
python3 "$SOURCE_TOP/device/gameconsole/r36s/tools/pack-pictures.py" "$BOOT_TMP" \
    --report "$OUTDIR/boot-pictures.json" || die "profile picture packing failed"
if [ "$PICTURE_FORMAT" = rle8 ]; then
    "$PICTURE_PYTHON" "$SOURCE_TOP/device/gameconsole/r36s/tools/compress-pictures.py" "$BOOT_TMP" \
        --report "$OUTDIR/boot-picture-compression.json" || die "RLE8 picture compression failed"
fi
# Convenience bank has no production consumer; all 54 kernel DTBs remain in the
# downloadable kernel bundle and all selectable profile/root copies remain here.
rm -rf "$BOOT_TMP/DTBs"
# Keep the validated kernel artifact raw. Only the final private BOOT copy gets
# the deterministic gzip+metadata pair; never ship a redundant raw Image.
python3 "$SOURCE_TOP/device/gameconsole/r36s/tools/kernel-pack.py" \
    --loader "$SOURCE_TOP/packages/apps/Updater/image-updater/internal/ota/kernel-loader.cmd" \
    "$KERNEL_IMAGE_SRC" "$BOOT_TMP" || die "checked compressed-kernel packaging failed"

# andr36oid-build-v2.txt on BOOT: what the flasher and the system updater need to know
# about the image, so neither has to read system or vendor (EROFS) for it. UTF-8,
# one key=value per line, unknown keys are ignored:
#   format=2                       requires the accompanying current SD flasher
#   system_fs, vendor_fs           erofs or ext4
#   ro.andr36oid.version           from system/product/build.prop
#   ro.product.build.version.incremental   the same file
#   ro.lineage.device, ro.product.system.device, ro.treble.enabled
#                                  from system/build.prop
#   vendor_first_stage_mount=1     vendor's fstab.rk30board mounts by-name/vendor
#                                  with first_stage_mount
#   vendor_vintf=1                 vendor has etc/vintf/manifest.xml
#   game_systems=Name[:flag...],...   the game systems this build runs, in offer
#                                  order, from common/PortMaster/game-systems.txt
#                                  (flags: primary, chosen, WxH; see that file)
# Current readers prefer v2; the old filename is deliberately absent from new
# factory images so released SD flashers reject the changed profile layout.
# game_systems_line: the game_systems= line, every name checked against the
# console's own lists, so the flasher never offers a system this build refuses
game_systems_line() {
    local list=$SOURCE_TOP/device/gameconsole/common/PortMaster/game-systems.txt
    local broker=$SOURCE_TOP/device/gameconsole/common/PortMaster/broker/andr36oid-containers.sh
    local release=$SOURCE_TOP/device/gameconsole/common/PortMaster/erofs-tools/andr36oid-release.h
    local valid optin name flags flag lower entry out= primary=0 chosen
    [ -f "$list" ] || die "no $list"
    valid=$(sed -n 's/^container_valid_system() { case "$1" in \([a-z0-9|]*\)).*/|\1|/p' "$broker")
    optin=$(sed -n 's/^    case "${2:-}" in \([a-z0-9|]*\)) return 0;; esac$/|\1|/p' "$broker")
    [ -n "$valid" ] && [ -n "$optin" ] || die "cannot read the system lists in $broker"
    while read -r name flags; do
        case "$name" in ''|'#'*) continue ;; esac
        lower=$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]')
        case "$valid" in *"|$lower|"*) ;; *) die "game-systems.txt: the console has no system $name" ;; esac
        grep -q "strcasecmp(value,\"$lower\")" "$release" || die "game-systems.txt: andr36oid-release.h refuses $name"
        entry=$name chosen=0
        for flag in $flags; do
            case "$flag" in
                primary) primary=1 ;;
                chosen) chosen=1 ;;
                [1-9]*x[1-9]*) case "$flag" in *[!0-9x]*) die "game-systems.txt: bad screen $flag for $name" ;; esac ;;
                *) die "game-systems.txt: unknown flag $flag for $name" ;;
            esac
            entry=$entry:$flag
        done
        case "$optin" in
            *"|$lower|"*) [ "$chosen" = 1 ] || die "game-systems.txt: the console starts $name only once chosen; mark it chosen" ;;
            *) [ "$chosen" = 0 ] || die "game-systems.txt: the console starts $name on its own; it is not chosen" ;;
        esac
        case ",$out," in *",$name,"*|*",$name:"*) die "game-systems.txt: $name twice" ;; esac
        out=${out:+$out,}$entry
    done < "$list"
    [ -n "$out" ] && [ "$primary" = 1 ] || die "game-systems.txt lists no primary system"
    echo "game_systems=$out"
}
build_info() {
    local f key
    prop() { # prop <file> <key>
        f=$OUTDIR/$1
        [ -f "$f" ] || die "no $f for andr36oid-build-v2.txt"
        grep -m1 "^$2=" "$f" || die "$2 is missing from $f"
    }
    echo "format=2"
    echo "bootloader_chain=${BOOTLOADER_FLAVOUR:-${ANDR36OID_BOOTLOADER_FLAVOUR:-classic}}"
    if [ "${BOOTLOADER_FLAVOUR:-${ANDR36OID_BOOTLOADER_FLAVOUR:-classic}}" = classic ]; then
        sum=$(sha256sum "$SOURCE_TOP/device/gameconsole/common/bootloader/classic/uboot.img")
        echo "bootloader_uboot_sha256=${sum%% *}"
    fi
    if [ "$F2FS_COMPRESSION" = lz4 ]; then
        echo "min_installer_format=3"
        echo "f2fs_compression=lz4"
        echo "userdata_compression=$USERDATA_COMPRESSION"
    else
        echo "min_installer_format=2"
    fi
    echo "layout=prepared-1"
    # release-2: every game system on a partition called LINUX (the new flasher looks for it). Consoles take it
    # by update once they carry the updater that accepts both tags (Updater 6528bfd, bridge build 2026-12-09).
    echo "subsystem=release-2"
    echo "profiles=pictures-1"
    local release kernel_line gpu_variant
    release=
    for f in "$OUTDIR/obj/KERNEL_OBJ/include/config/kernel.release" "$OUTDIR/obj/KERNEL_OBJ/kernel.release"; do
        if [ -s "$f" ]; then release=$(head -n 1 "$f"); break; fi
    done
    case "$release" in
        4.19.*) kernel_line=4.19 ;;
        5.10.*) kernel_line=5.10 ;;
        *) die "missing or unsupported prebuilt kernel release for v2 metadata: $release" ;;
    esac
    gpu_variant=gles
    if [ -f "$OUTDIR/vendor/etc/permissions/android.hardware.vulkan.version.xml" ]; then gpu_variant=vulkan; fi
    echo "kernel_line=$kernel_line"
    echo "gpu_variant=$gpu_variant"
    echo "system_fs=$SYSTEM_FS"
    echo "vendor_fs=$VENDOR_FS"
    for key in ro.andr36oid.version ro.product.build.version.incremental; do
        prop system/product/build.prop "$key"
    done
    for key in ro.lineage.device ro.product.system.device ro.treble.enabled; do
        prop system/build.prop "$key"
    done
    f=$OUTDIR/vendor/etc/fstab.rk30board
    grep -q "by-name/vendor" "$f" && grep -q "first_stage_mount" "$f" ||
        die "vendor's fstab.rk30board doesn't mount vendor in the first stage"
    echo "vendor_first_stage_mount=1"
    grep -q "manifest" "$OUTDIR/vendor/etc/vintf/manifest.xml" || die "vendor has no vintf manifest"
    echo "vendor_vintf=1"
    game_systems_line
}
rm -f "$BOOT_TMP/andr36oid-build.txt"
build_info > "$BOOT_TMP/andr36oid-build-v2.txt"
# The same file goes next to the packed image as <image>.build.txt, for the release
BUILD_INFO_TEXT=$(cat "$BOOT_TMP/andr36oid-build-v2.txt")
echo "andr36oid-build-v2.txt:"; sed 's/^/    /' "$BOOT_TMP/andr36oid-build-v2.txt"

if ! command -v mcopy >/dev/null 2>&1; then
    echo "mtools (mcopy) not found. Install mtools."
    exit 1
fi
export MTOOLS_SKIP_CHECK=1

# copy files one-by-one to avoid trying to create '.' or '..' entries. Any mcopy
# failure (usually: BOOT is full) stops the build.
cd "$BOOT_TMP"
shopt -s dotglob nullglob
for f in * .*; do
    [ "$f" = "." ] && continue
    [ "$f" = ".." ] && continue
    # if it's a directory, mcopy -s will copy recursively
    mcopy -s -i "$BOOT_IMG" "$f" ::/ || die "could not copy $f to BOOT (full? $(du -sh --apparent-size "$BOOT_TMP" | cut -f1) to copy)"
done
cd - >/dev/null

# Check: every file is on BOOT, and the ones a start needs are byte for byte
want=$(cd "$BOOT_TMP" && find . -type f | wc -l)
have=$(mdir -/ -b -i "$BOOT_IMG" ::/ | grep -vc '/$' || true)
[ "$want" = "$have" ] || die "BOOT has $have files, expected $want"
for f in Image.gz Image.gz.meta ramdisk.uimg ramdisk-stock.uimg boot.ini boot.ini-android rk3326-r36s-android.dtb \
    ramdisk-recovery.uimg andr36oid-build-v2.txt; do
    [ -f "$BOOT_TMP/$f" ] || die "$f is missing from the BOOT files"
    mtype -i "$BOOT_IMG" "::/$f" | cmp -s - "$BOOT_TMP/$f" || die "$f on BOOT differs from the build's"
done
echo "BOOT: $have files checked, $(mdir -i "$BOOT_IMG" ::/ | sed -n 's/^ *\([0-9 ]*\) bytes free.*/\1/p' | tr -d ' ') bytes free"

# A full factory BOOT must still accommodate the independent OTA installer and
# at least 16 MiB beyond its measured reserve/scratch. Use the actual FAT free
# clusters and metadata tied to the exact installer this system build packed.
python3 "$SOURCE_TOP/packages/apps/Updater/image-updater/tools/check-boot-headroom.py" \
    --boot-dir "$BOOT_TMP" --fat-image "$BOOT_IMG" --report "$OUTDIR/boot-headroom.json" \
    "$OUTDIR/system/bin/andr36oid-ota" \
    "$SOURCE_TOP/packages/apps/Updater/image-updater/prebuilt/boot-budget.json" || die "factory BOOT lacks recoverable-update headroom"

echo "Embedding BOOT filesystem into $IMGNAME at sector $p1_start..."
dd if="$BOOT_IMG" of="$IMGNAME" bs=512 seek="$p1_start" conv=notrunc,fsync status=none

echo "Copying system image into partition 2 ($SYSTEM_FS)..."
SYS_SRC="$OUTDIR/system.img"
SYS_RAW="$TMPDIR/system.raw.img"
SYS_EROFS="$TMPDIR/system.erofs"

if [ ! -f "$SYS_SRC" ]; then
    echo "System image not found at $SYS_SRC"
    exit 1
fi

if file "$SYS_SRC" | grep -qi "Android sparse image"; then
    if command -v simg2img >/dev/null 2>&1; then
        simg2img "$SYS_SRC" "$SYS_RAW"
    else
        echo "System image is Android sparse and simg2img is not installed."
        exit 1
    fi
else
    cp "$SYS_SRC" "$SYS_RAW"
fi
# ext4 -> EROFS, shared by the system and vendor partitions. The build makes ext4
# (with Android's owners, modes, SELinux labels and file capabilities);
# erofs/ext4-to-erofs.sh carries all of them over unchanged.
if [ "$SYSTEM_FS" = erofs ]; then
    to_erofs "$SYS_RAW" "$SYS_EROFS" system
    rm -f "$SYS_RAW"
    mv "$SYS_EROFS" "$SYS_RAW"
fi
if [ "$(stat -c %s "$SYS_RAW")" -gt $((p2_sectors * 512)) ]; then
    die "the system image is larger than the system partition"
fi
dd if="$SYS_RAW" of="$IMGNAME" bs=512 seek="$p2_start" conv=notrunc,fsync status=none

echo "Copying vendor image into the vendor partition..."
dd if="$VENDOR_RAW" of="$IMGNAME" bs=512 seek="$VENDOR_START" conv=notrunc,fsync status=none

# metadata and cache get an empty ext4 here, so Magisk finds /metadata on the
# very first boot. Android's own mke2fs, the host one may enable ext4 features
# the 4.19 kernel does not know.
HOSTBIN=${ANDROID_HOST_OUT:-../../../out/host/linux-x86}/bin
mkfs_part() { # mkfs_part <label> <start sector> <end sector>
    local img="$TMPDIR/$1.img"
    truncate -s $((($3 - $2 + 1) * 512)) "$img"
    MKE2FS_CONFIG="$HOSTBIN/mke2fs.conf" "$HOSTBIN/mke2fs" -q -t ext4 -F -b 4096 -L "$1" "$img"
    dd if="$img" of="$IMGNAME" bs=512 seek="$2" conv=notrunc,fsync status=none
    rm -f "$img"
}
mkfs_part metadata 884736 917503
mkfs_part cache 925696 1081343

# AUTOAPK: every APK the build bundles with its .yml, the first-start settings in
# .andr36oid/firstrun, and a README for people adding their own from a PC
echo "Making AUTOAPK..."
APPS_SRC="$OUTDIR/autoapk"
[ -d "$APPS_SRC" ] || die "no $APPS_SRC (the bundled apps)"
APPS_IMG="$TMPDIR/autoapk.img"
truncate -s $((AUTOAPK_SECTORS * 512)) "$APPS_IMG"
$MKFS_FAT -F 32 -n AUTOAPK "$APPS_IMG" > /dev/null
cp AUTOAPK-README.txt "$APPS_SRC/README.txt"
(
    cd "$APPS_SRC"
    shopt -s dotglob nullglob
    for f in *; do
        mcopy -s -i "$APPS_IMG" "$f" ::/ || die "could not copy $f to AUTOAPK"
    done
)
want=$(cd "$APPS_SRC" && find . -type f | wc -l)
have=$(mdir -/ -b -i "$APPS_IMG" ::/ | grep -vc '/$' || true)
[ "$want" = "$have" ] || die "AUTOAPK has $have files, expected $want"
for f in "$APPS_SRC"/*.apk; do
    mtype -i "$APPS_IMG" "::/${f##*/}" | cmp -s - "$f" || die "${f##*/} on AUTOAPK differs from the build's"
done
echo "AUTOAPK: $have files, $(du -sh --apparent-size "$APPS_SRC" | cut -f1) of 2 GiB"
dd if="$APPS_IMG" of="$IMGNAME" bs=1M seek=$((AUTOAPK_START * 512)) oflag=seek_bytes conv=notrunc,sparse,fsync status=none
rm -f "$APPS_IMG"

sync "$IMGNAME"
parted -s "$IMGNAME" unit s print

IMG_DONE=1
echo "Done, created $IMGNAME!"
rm -rf "$BOOT_IMG" "$BOOT_TMP" "$SYS_RAW" "$VENDOR_RAW"
# ANDR36OID_PACK=xz (default, releases): xz -9 on every core, about 17% smaller than
# the old pigz .zip (1483 instead of 1791 MB for build 20261017-2046) for about 3.5
# minutes. -T0 writes independent blocks, so xz, Etcher and our flasher can unpack
# them in parallel. 7-Zip opens it.
# ANDR36OID_PACK=gz (test builds): pigz -1, seconds instead of minutes (EROFS is
# compressed already, so -1 is nearly as small). gzip only keeps
# the size modulo 4 GiB, so the real one goes next to it in .img.gz.size for the
# flasher's progress bar.
case ${ANDR36OID_PACK:-xz} in
    xz) EXT=xz; PACK="xz -9 -T0 -c" ;;
    gz) EXT=gz; PACK="pigz -1 -c" ;;
    *) die "ANDR36OID_PACK must be xz or gz, not $ANDR36OID_PACK" ;;
esac
$PACK "$IMGNAME" > "$IMGNAME.$EXT.part" && mv "$IMGNAME.$EXT.part" "$IMGNAME.$EXT" ||
    { rm -f "$IMGNAME.$EXT.part"; die "$EXT could not pack $IMGNAME"; }
[ "$EXT" = gz ] && stat -c %s "$IMGNAME" > "$IMGNAME.gz.size"
sha256sum "$IMGNAME.$EXT" > "$IMGNAME.$EXT.sha256"
printf '%s\n' "$BUILD_INFO_TEXT" > "$IMGNAME.$EXT.build.txt"
echo "Packaged $IMGNAME.$EXT"
