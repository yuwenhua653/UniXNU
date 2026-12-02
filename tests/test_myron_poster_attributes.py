#!/usr/bin/env python3
"""Compile and run the exact production observer with synthetic paths and native attribute replies."""
import argparse
from pathlib import Path
import subprocess
import tempfile

def main():
    args = argparse.ArgumentParser()
    args.add_argument("--cc", default="cc")
    args.add_argument("--device", type=Path, required=True)
    options = args.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        patch = (options.device / "patches/xnu/myron-poster-attributes.patch").read_text()
        added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+"))
        helper = added[added.index("static __attribute__((noinline)) void"):]
        (root / "query.h").write_text(helper[:helper.index("\n#endif")] + "\n")
        source = root / "observer.c"
        source.write_text(r'''#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static void log_text(char *s, size_t cap, size_t *n, const char *v) {
 while (*v && *n+1 < cap) s[(*n)++] = *v++;
 s[*n] = 0;
}
static void log_number(char *s, size_t cap, size_t *n, const char *k, uint64_t v) {
 char buf[48]; snprintf(buf, sizeof(buf), "%s%llu\n", k, (unsigned long long)v);
 log_text(s,cap,n,buf);
}
#include <stdbool.h>
#include "MyronPosterAttributes.h"
#define ATTR_CMN_DATA_PROTECT_FLAGS (1u << 20)
#define ATTR_CMN_USERACCESS (1u << 21)
enum { VDIR = 2, VREG = 1 };
struct mount_stats { const char *f_fstypename, *f_mntonname; };
typedef struct mount_stats *mount_t;
struct vnode { int kind; const char *name, *path; mount_t mount; };
typedef struct vnode *vnode_t;
struct proc { const char *p_name; };
typedef struct proc *vfs_context_t;
static int vnode_vtype(vnode_t vp) { return vp->kind; }
static struct proc *vfs_context_proc(vfs_context_t ctx) { return ctx; }
static mount_t vnode_mount(vnode_t vp) { return vp->mount; }
static mount_t vfs_statfs(mount_t m) { return m; }
static const char *vnode_getname(vnode_t vp) { return vp->name; }
static void vnode_putname(const char *leaf) { assert(leaf != NULL); }
static int vn_getpath(vnode_t vp, char *path, int *len) {
 if (!vp->path || strlen(vp->path)+1 > (unsigned)*len) return 2;
 strcpy(path, vp->path); *len=(int)strlen(path)+1; return 0;
}
#include "query.h"
#define BASE "/private/var/mobile/Containers/Data/Application/01234567-89ab-cdef-0123-456789abcdef/Library/Application Support/PRBPosterExtensionDataStore/"
int main(void) {
 char out[2048] = {0};
 size_t n=0;
 unsigned version=0;
 assert(poster_role(BASE "59", &version)==0 && version==59);
 assert(poster_role(BASE "60/Extensions", &version)==1 && version==60);
 assert(poster_role(BASE "61/GalleryCache", &version)==2 && version==61);
 assert(poster_role(BASE "59/GalleryCache/ordinary-file", &version)==-1);
 assert(poster_role(BASE "59/GalleryCache2", &version)==-1);
 assert(poster_role(BASE "4294967296", &version)==-1);
 assert(poster_role(BASE "0/Extensions", &version)==-1);
 assert(poster_role("/var/mobile/Containers/Data/Application/x", &version)==-1);
 assert(poster_role("/private/preboot/mobile/Containers/Data/Application/01234567-89ab-cdef-0123-456789abcdef/Library/Application Support/PRBPosterExtensionDataStore/59", &version)==-1);
 assert(poster_role("/var/mobile/Containers/Data/Application/01234567-89ab-cdef-0123-456789abcdef/Library/Application Support/OtherAppStore/59", &version)==-1);
 assert(myron_poster_attrs_pending(3));
 struct mount_stats mount = {"apfs","/private/var"};
 struct vnode dir = {VDIR,"59",BASE "59",&mount};
 struct proc proc = {"OtherApp"};
 unsigned both = ATTR_CMN_DATA_PROTECT_FLAGS | ATTR_CMN_USERACCESS;
 myron_poster_attr_observe(NULL,&dir,both,both,4,7,0);
 myron_poster_attr_observe(&proc,&dir,both,both,4,7,0);
 proc.p_name="PosterBoard"; dir.kind=VREG;
 myron_poster_attr_observe(&proc,&dir,both,both,4,7,0);
 dir.kind=VDIR; mount.f_mntonname="/private/preboot";
 myron_poster_attr_observe(&proc,&dir,both,both,4,7,0);
 mount.f_mntonname="/private/var"; mount.f_fstypename="hfs";
 myron_poster_attr_observe(&proc,&dir,both,both,4,7,0);
 mount.f_fstypename="apfs";
 myron_poster_attr_observe(&proc,&dir,0,both,4,7,0);
 assert(poster_complete == 0);
 myron_poster_attr_observe(&proc,&dir,both,both,0,5,0);
 myron_poster_attrs_record(BASE "60", 1, 1, 4, 0, 0);
 myron_poster_attrs_record(BASE "59/Extensions", 1, 0, 0, 0, 0);
 myron_poster_attrs_record(BASE "59/Extensions", 2, 0, 0, 0, 13);
 myron_poster_attrs_record(BASE "60/GalleryCache", 1, 1, 3, 0, 0);
 assert(!myron_poster_attrs_pending(1) && myron_poster_attrs_pending(2));
 myron_poster_attrs_record(BASE "60/GalleryCache", 2, 2, 0, 4, 0);
 assert(!myron_poster_attrs_pending(3));
 myron_log_poster_attrs(out, sizeof(out), &n);
 assert(strstr(out,"[PosterBoard directory version protection]\nstore_version=59\ngetattr_errno=0\nattribute_returned=1\nprotection_class=0\n"));
 assert(strstr(out,"[PosterBoard directory version useraccess]\nstore_version=59\ngetattr_errno=0\nattribute_returned=1\naccess_rwx=5\n"));
 assert(strstr(out,"[PosterBoard directory Extensions protection]\nstore_version=59\ngetattr_errno=0\nattribute_returned=0\n["));
 assert(strstr(out,"[PosterBoard directory Extensions useraccess]\nstore_version=59\ngetattr_errno=13\nattribute_returned=0\n["));
 assert(strstr(out,"[PosterBoard directory GalleryCache protection]\nstore_version=60\ngetattr_errno=0\nattribute_returned=1\nprotection_class=3\n"));
 assert(!strstr(out,"01234567") && !strstr(out,"protection_class=4"));
 return 0;
}
''')
        binary = root / "observed"
        subprocess.run([options.cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-I",
                        str((options.device / "package").resolve()), str(source), "-o", str(binary)], check=True)
        subprocess.run([str(binary)], check=True)

if __name__ == "__main__":
    main()
