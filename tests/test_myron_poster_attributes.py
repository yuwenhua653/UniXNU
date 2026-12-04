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
        io_patch = (options.device / "patches/xnu/myron-poster-io.patch").read_text()
        additions = "\n".join(line[1:] for line in io_patch.splitlines() if line.startswith("+"))
        io_helper = additions[additions.index("static __attribute__((noinline)) void"):]
        (root / "open.h").write_text(io_helper[:io_helper.index("\n#endif")] + "\n")
        for call in ("want_create ? 2 : 1, active", "3, active",
                     "0, 0, 0, _err", "4, 1, protection, _err", "5, returned, returned"):
            assert io_patch.count(call) == 1
        source = root / "observer.c"
        source.write_text(r'''#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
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
#ifndef snprintf
#define snprintf(buf,n,...) (snprintf)(buf,n,__VA_ARGS__)
#endif
#include "MyronPosterIO.h"
#define ATTR_CMN_DATA_PROTECT_FLAGS (1u << 20)
#define ATTR_CMN_USERACCESS (1u << 21)
enum { VDIR = 2, VREG = 1 };
struct vfsstatfs { const char *f_fstypename, *f_mntonname; };
typedef struct vfsstatfs *mount_t;
struct vnode { int kind; const char *name, *path; mount_t mount; };
typedef struct vnode *vnode_t;
struct proc { char p_name[33]; };
typedef struct proc *vfs_context_t;
typedef struct proc *proc_t;
struct componentname { const char *cn_nameptr; int cn_namelen,cn_flags; };
struct vnode_attr { unsigned active,va_dataprotect_class; };
#define VATTR_IS_ACTIVE(v,field) ((v)->active)
#ifndef EJUSTRETURN
#define EJUSTRETURN 5002
#endif
enum { EKEEPLOOKING=5001, ISLASTCN=1 };
static unsigned test_vid=7;
static unsigned vnode_vid(vnode_t vp){assert(vp);return test_vid;}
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
/* XNU's freestanding string.h exposes strnstr and omits unbounded strstr. */
static const char *kernel_strnstr(const char *s,const char *needle,size_t cap) {
 size_t n=strnlen(s,cap), k=strlen(needle);
 if (k>n) return NULL;
 for (size_t i=0;i<=n-k;++i) if (!memcmp(s+i,needle,k)) return s+i;
 return NULL;
}
#define strnstr(s,needle,n) kernel_strnstr((s),(needle),(n))
#define strstr(...) XNU_KERNEL_HAS_NO_STRSTR
#include "open.h"
#undef strstr
#undef strnstr
#define BASE "/private/var/mobile/Containers/Data/Application/01234567-89ab-cdef-0123-456789abcdef/Library/Application Support/PRBPosterExtensionDataStore/"
int main(void) {
 char out[4096] = {0};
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
 struct vfsstatfs mount = {"apfs","/private/var"};
 struct vnode dir = {VDIR,"59",BASE "59",&mount};
 struct proc proc = {"OtherApp"};
 unsigned both = ATTR_CMN_DATA_PROTECT_FLAGS | ATTR_CMN_USERACCESS;
 myron_poster_attr_observe(NULL,&dir,both,both,4,7,0);
 myron_poster_attr_observe(&proc,&dir,both,both,4,7,0);
 strcpy(proc.p_name,"PosterBoard"); dir.kind=VREG;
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
 static const char native_db[]="PBFPosterExtensionDataStoreSQLiteDatabase.sqlite3";
 struct componentname db_name={native_db,(int)sizeof(native_db)-1,ISLASTCN};
 struct componentname gallery={"GalleryCache",12,ISLASTCN};
 struct componentname unrelated={"other.sqlite",12,ISLASTCN};
 myron_poster_discovery(&proc,&dir,&db_name,false,ENOENT);
 myron_poster_discovery(&proc,&dir,&db_name,false,EACCES);
 myron_poster_discovery(&proc,&dir,&db_name,false,EJUSTRETURN);
 myron_poster_discovery(&proc,&dir,&unrelated,false,EACCES);
 myron_poster_discovery(&proc,&dir,&gallery,true,EACCES);
 assert(poster_io[PosterStoreDb][6].failed==1 && poster_io[PosterStoreDb][6].first_errno==ENOENT);
 assert(poster_io[PosterStoreDb][7].failed==1 && poster_io[PosterStoreDb][7].first_errno==EACCES);
 assert(poster_io[PosterStoreDir][9].failed==1 && poster_io[PosterStoreDir][9].first_errno==EACCES);
 struct componentname database={"test.sqlite",11,ISLASTCN};
 myron_observe_poster_io(&proc,&dir,&database,2,1,3,EKEEPLOOKING);
 assert(!poster_io[PosterStoreDb][2].failed);
 myron_observe_poster_io(&proc,&dir,&database,2,1,3,13);
 myron_observe_poster_io(&proc,&dir,&database,2,1,3,0);
 myron_observe_poster_io(&proc,&dir,&database,2,1,3,2);
 myron_observe_poster_io(&proc,&dir,NULL,4,1,3,1);
 struct vnode db={VREG,"test.sqlite",BASE "59/test.sqlite",&mount};
 myron_observe_poster_io(&proc,&db,NULL,0,0,0,0);
 assert(poster_io[PosterStoreDb][0].ok==1 && poster_io[PosterStoreDir][4].first_errno==1);
 assert(!myron_poster_waiting_read());
 myron_observe_poster_io(&proc,&dir,NULL,4,1,4,0);
 assert(myron_poster_waiting_read());
 struct vnode other=dir;
 myron_observe_poster_io(&proc,&other,NULL,5,1,4,0);
 ++test_vid;myron_observe_poster_io(&proc,&dir,NULL,5,1,4,0);
 assert(myron_poster_waiting_read());
 --test_vid;myron_observe_poster_io(&proc,&dir,NULL,5,1,0,0);
 assert(!myron_poster_waiting_read());
 strcpy(proc.p_name,"Preferences");
 myron_observe_poster_io(&proc,&dir,&database,2,1,3,13);
 assert(poster_io[PosterStoreDb][2].failed==2);
 strcpy(proc.p_name,"PosterBoard");database.cn_flags=0;
 myron_observe_poster_io(&proc,&dir,&database,2,1,3,13);
 assert(poster_io[PosterStoreDb][2].failed==2);
 mount.f_mntonname="/";
 #define STOCK "/Library/Wallpaper/Collections/Common.wallpaperCollection/Wallpapers/7565.wallpaper/"
 struct vnode image={VREG,"Blue Light.HEIC",STOCK "7565.iOS_17_Floating-414w-896h@2x~iphone.ca/assets/Blue Light.HEIC",&mount};
 strcpy(proc.p_name,"DemoProviderPosterExtension");
 myron_observe_poster_io(&proc,&image,NULL,0,0,0,0);
 assert(poster_io[PosterFloatingHeic][0].ok==1);
 image.path="/private/var/mobile/Media/DCIM/Blue Light.HEIC";
 myron_observe_poster_io(&proc,&image,NULL,0,0,0,0);
 assert(poster_io[PosterFloatingHeic][0].ok==1);
 assert(poster_art_kind(STOCK "7565.iOS_17_Background-414w-896h@2x~iphone.ca","main.caml")==PosterBackgroundCaml);
 n=0;myron_log_poster_io(out,sizeof(out),&n);
 assert(strstr(out,"kind=store_db op=compound_create ok=1 failures=2 errno=13 class_requested=1 class=3"));
 assert(strstr(out,"poster_class directory=version version=59 set_class=4 set_errno=0 get_errno=0 returned=1 read_class=0"));
 assert(!strstr(out,"test.sqlite") && !strstr(out,"Blue Light") && !strstr(out,"01234567"));
 return 0;
}
''')
        binary = root / "observed"
        subprocess.run([options.cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-I",
                        str((options.device / "package").resolve()), str(source), "-o", str(binary)], check=True)
        subprocess.run([str(binary)], check=True)

if __name__ == "__main__":
    main()
