#!/usr/bin/env python3
"""Compile the actual selector + positioned-read implementation against real headers.

Host libblkid is deliberately wrapped to simulate Android 11's missing EROFS
probe. This is a native regression test, not an Android recovery boot test.
"""
from pathlib import Path
import os
import subprocess
import tempfile

TOP = Path(__file__).resolve().parents[4]
def function(file, name):
    text = (TOP / file).read_text()
    start = text.index(name)
    body = text.index("{", start)
    level, end = 1, body + 1
    while level:
        level += (text[end] == "{") - (text[end] == "}")
        end += 1
    return text[start:end]

source = r'''#include <fcntl.h>
#include <unistd.h>
#include <cstring>
#include <cstdlib>
#include <cassert>
#include <cstdint>
#include <android-base/file.h>
#include <fstab/fstab.h>
static int probes;
static char* blkid_get_tag_value(void*, const char*, const char*) { ++probes; return nullptr; }
namespace android { namespace base {
''' + function("system/core/base/file.cpp", "bool ReadFullyAtOffset(") + r'''
} namespace fs_mgr {
''' + function("system/core/fs_mgr/fs_mgr_fstab.cpp", "FstabEntry* GetEntryForMountPoint(") + "\n" + function("system/core/fs_mgr/fs_mgr_fstab.cpp", "FstabEntry* GetEntryForMountPointTryDetectFs(") + r'''
}}
int main(int argc, char** argv) {
 assert(argc == 2);
 using namespace android::fs_mgr;
 int fd = open(argv[1], O_RDWR | O_CREAT | O_TRUNC, 0600); assert(fd >= 0);
 assert(!ftruncate(fd,4096));
 Fstab entries;
 for (const char* type : {"ext4", "erofs"}) {
   FstabEntry e; e.blk_device=argv[1]; e.mount_point="/vendor"; e.fs_type=type; entries.push_back(e);
 }
 const unsigned char magic[]={0xe2,0xe1,0xf5,0xe0};
 assert(pwrite(fd,magic,4,1024)==4);
 assert(GetEntryForMountPointTryDetectFs(&entries,"/vendor")==&entries[1]);
 assert(probes==0); // EROFS does not rely on host libblkid's newer probe.
 assert(!GetEntryForMountPointTryDetectFs(nullptr,"/vendor"));
 assert(!GetEntryForMountPointTryDetectFs(&entries,"/unknown"));
 assert(!ftruncate(fd,0));
 assert(GetEntryForMountPointTryDetectFs(&entries,"/vendor")==&entries[0]);
 assert(probes==1); close(fd);
}
'''
with tempfile.TemporaryDirectory(prefix="erofs-selector.") as tmp:
    root=Path(tmp); (root/"test.cpp").write_text(source)
    subprocess.run([os.environ.get("CXX","g++"),"-std=c++17","-Wall","-Wextra","-Werror",
                    "-I"+str(TOP/"system/core/base/include"),
                    "-I"+str(TOP/"system/core/fs_mgr/include_fstab"),
                    str(root/"test.cpp"),"-o",str(root/"test")],check=True)
    subprocess.run([str(root/"test"),str(root/"image")],check=True)
print("PASS actual EROFS selector + ReadFullyAtOffset; missing old libblkid probe, truncated input, null/unknown paths")
