#!/bin/bash
# Convert an Android ext4 image (raw or sparse) into an EROFS image for the
# kernel's fs/erofs (backported from Linux 5.4). mkimg.sh uses it for system.
#
#   sudo erofs/ext4-to-erofs.sh system.img system.erofs
#
# Owner, group, mode, SELinux labels and file capabilities are copied from the
# ext4 image as they are. Needs root (debugfs rdump only keeps owners as root),
# debugfs (e2fsprogs), simg2img for sparse input, python3 and mkfs.erofs +
# fsck.erofs from erofs-utils 1.8 or newer (MKFS_EROFS / FSCK_EROFS to point at
# them). 1.7.1 (Ubuntu 24.04's package) writes broken small files from a tar
# when compression is on: fsck.erofs finds them, so the script stops.
#
# Format: the 5.4 driver reads compacted indexes and lz4 0padding (incompat bit
# 0x1) and nothing newer, so no big pclusters (-C), ztailpacking, fragments or
# dedupe. lz4hc level 9: same unpacking cost as lz4, 5% smaller; level 12 saves
# only 1 MB more and takes 2.6x as long. The old staging driver (before kernel
# 584131129) needed EROFS_COMPRESS="-zlz4hc,9 -Elegacy-compress".
# Set EROFS_COMPRESS="" for an uncompressed image.
set -euo pipefail

src=${1:?usage: ext4-to-erofs.sh <ext4 image> <erofs out>}
out=${2:?usage: ext4-to-erofs.sh <ext4 image> <erofs out>}
here=$(cd "$(dirname "$0")" && pwd)
compress=${EROFS_COMPRESS--zlz4hc,9}
tool_dir=${A36_EROFS_TOOLS_DIR:-/andr36oid/tooling/erofs-utils}
mkfs=${MKFS_EROFS:-$tool_dir/mkfs.erofs}
fsck=${FSCK_EROFS:-$tool_dir/fsck.erofs}
debugfs=${DEBUGFS:-/usr/sbin/debugfs}
export PATH=$PATH:/sbin:/usr/sbin

[ "$(id -u)" = 0 ] || { echo "Must be root (debugfs rdump keeps owners only as root)"; exit 1; }
for t in "$debugfs" "$mkfs" "$fsck" python3; do
    command -v "$t" >/dev/null || { echo "$t not found"; exit 1; }
done
version=$("$mkfs" --version 2>&1 || true)
if ! printf '%s\n' "$version" | grep -Eq 'erofs-utils\) (1\.([89]|[1-9][0-9])|[2-9])'; then
    echo "Unsupported mkfs.erofs: $mkfs ($version). Need erofs-utils >=1.8; 1.7 corrupts compressed tar input." >&2
    exit 1
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/ext4-to-erofs.XXXXXX")
trap 'rm -rf "$work"' EXIT

img=$src
if file "$src" | grep -qi "Android sparse image"; then
    simg2img "$src" "$work/raw.img"
    img=$work/raw.img
fi

if [ "${EROFS_AUTHORITATIVE:-0}" = 1 ]; then
    # Used by the opt-in vendor build. In particular rdump does not reliably
    # retain directory owners/modes, and ea_list can abbreviate xattr values.
    python3 "$here/ext4-image-tar.py" "$img" |
        "$mkfs" --quiet -T0 -b4096 -C4096 -E^ztailpacking,^fragments,^dedupe,^xattr-name-filter $compress --tar=f "$out"
    python3 "$here/ext4-image-tar.py" "$img" --verify "$out" --fsck "$fsck"
    exit
fi

mkdir "$work/tree"
"$debugfs" -R "rdump / $work/tree" "$img" >/dev/null 2>&1
rmdir "$work/tree/lost+found" 2>/dev/null || true

# One ea_list per path, relative to the image root
(cd "$work/tree" && find .) | sed -e 's#^\./#/#' -e 's#^\.$#/#' -e 's#^#ea_list #' > "$work/cmds"
"$debugfs" -f "$work/cmds" "$img" > "$work/ea.txt" 2>/dev/null

# The volume label of the ext4 image, if any, is kept
label=$("$debugfs" -R stats "$img" 2>/dev/null | sed -n 's/^Filesystem volume name: *//p')
[ "$label" = "<none>" ] && label=

# shellcheck disable=SC2086 # $compress is a list of options
python3 "$here/ext4tar.py" "$work/tree" "$work/ea.txt" |
    "$mkfs" --quiet -T0 ${label:+-L "$label"} $compress --tar=f "$out"

"$fsck" "$out" >/dev/null || { echo "fsck.erofs: $out is broken"; exit 1; }
echo "$out: $(($(stat -c %s "$out") / 1048576)) MiB (ext4 image: $(($(stat -c %s "$img") / 1048576)) MiB)"
