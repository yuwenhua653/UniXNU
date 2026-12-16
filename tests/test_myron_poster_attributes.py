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
        # Exercise the production eligibility, fixed-field packing and post-copy guards.
        def extract(name, begin, end="\n#endif"):
            block = added[added.index(begin):]
            (root / name).write_text(block[:block.index(end)] + "\n")
        extract("request.h", "const uint32_t myron_requested = alp->commonattr;")
        extract("capacity.h", "ab.myron_dir_requested = ab.myron_dir_requested &&")
        extract("pack.h", "uint32_t protection = vap->va_dataprotect_class;", "ATTR_PACK4((*abp), protection);")
        extract("complete.h", "if (!is_bulk && !error && uio_isuserspace(auio)")
        # Extract the descriptor's original success/support checks and fallback.
        fd = patch[patch.index("--- a/bsd/kern/kern_descrip.c"):]
        assert "F_SETPROTECTIONCLASS" not in fd and "VNOP_SETATTR" not in fd
        branch = "\n".join(line[1:] for line in fd.splitlines() if line.startswith((" ", "+")))
        (root / "fcntl-reply.h").write_text(branch[branch.index("if (!error) {"):] + "\n")
        assert added.count("ATTR_PACK4((*abp), protection);") == 1
        assert "vap->va_dataprotect_class =" not in added
        io_patch = (options.device / "patches/xnu/myron-poster-io.patch").read_text()
        additions = "\n".join(line[1:] for line in io_patch.splitlines() if line.startswith("+"))
        io_helper = additions[additions.index("static inline bool\nmyron_phone_manifest"):]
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
struct vnode_attr { unsigned active,va_dataprotect_class,supported; };
#define VATTR_IS_SUPPORTED(v,field) ((v)->supported)
#define MYRON_EARLY_PROGRESS 1
enum { MNT_RDONLY=1, MNT_CPROTECT=128, PROTECTION_CLASS_DIR_NONE=0, PROTECTION_CLASS_D=4 };
typedef int uio_t;
static int uio_isuserspace(uio_t u) { return u; }
static uint64_t mount_flags;
static uint64_t vfs_flags(mount_t m) { assert(m); return mount_flags; }
static const char *boot_value;
static int PE_parse_boot_arg_str(const char *key, char *v, int n) {
 assert(!strcmp(key, "myron-poster-dir-class") && n > 2);
 if (!boot_value) return 0;
 snprintf(v,(size_t)n,"%s",boot_value);
 return 1;
}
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
#define STORE_BASE "/private/var/mobile/Containers/Data/Application/01234567-89ab-cdef-0123-456789abcdef/Library/Application Support/PRBPosterExtensionDataStore"
#define BASE STORE_BASE "/"
// Mock only the native reply envelope. Use XNU hook code for all Myron decisions.
struct envelope {
 int bulk,kind,user,active,supported,return_valid,pack_invalid,capacity,room,error;
 unsigned requested,valid,native;
};
static unsigned query(vfs_context_t ctx, vnode_t vp, struct envelope e) {
 struct mask { unsigned commonattr; } al={e.requested}, *alp=&al;
 char buf[12];
 struct mock_buf {
  unsigned myron_useraccess;
  bool myron_dir_requested;
  struct myron_dir_reply myron_dir;
  struct mask actual,valid;
  int allocated;
  char *base,*fixedcursor;
 } ab={.actual={e.valid},.valid={e.valid},.allocated=12,.base=buf,
       .fixedcursor=buf+12-e.room}, *abp=&ab;
 struct vnode_attr va={(unsigned)e.active,e.native,(unsigned)e.supported}, *vap=&va;
 int is_bulk=e.bulk,vtype=e.kind,auio=e.user,buf_size=e.capacity;
 int return_valid=e.return_valid,pack_invalid=e.pack_invalid,error=e.error;
 size_t copy_size=(size_t)(buf_size<12 ? buf_size : 12);
 #include "request.h"
 // As in vfs_attr_pack_internal, an invalid placeholder can appear supported.
 if (return_valid && pack_invalid && !va.supported) va.supported=va.active;
 #include "capacity.h"
 unsigned packed=e.native;
 if ((alp->commonattr & ATTR_CMN_DATA_PROTECT_FLAGS) && VATTR_IS_SUPPORTED(vap,va_dataprotect_class)) {
  #include "pack.h"
  if (e.room>=4) packed=protection;
 }
 if (error) packed=e.native; // no successful copyout
 #include "complete.h"
 assert(va.va_dataprotect_class==e.native && error==e.error);
 return packed;
}

// Keep the 32-bit return slot unchanged on native failure or ENOTSUP.
static int descriptor_class(struct proc context, vnode_t vp, unsigned native,
                            unsigned supported, int err, int32_t *retval) {
 struct vnode_attr va={1,native,supported};
 int error=err;
 #include "fcntl-reply.h"
 assert(va.va_dataprotect_class==native);
 return error;
}

static void test_replies(void) {
 const unsigned field=ATTR_CMN_DATA_PROTECT_FLAGS;
 const struct envelope ok={0,VDIR,1,1,1,1,0,12,4,0,field,field,0};
 struct vfsstatfs m={"apfs","/private/var"};
 struct vnode v={VDIR,"59",BASE "59",&m};
 struct proc p={"PosterBoard"};
 boot_value="1";
 #define SKIP(member,arg) do { struct envelope e=ok; e.member=(arg); assert(query(&p,&v,e)==0); } while(0)
 SKIP(bulk,1); SKIP(user,0); SKIP(kind,VREG); SKIP(active,0);
 SKIP(supported,0); SKIP(requested,ATTR_CMN_USERACCESS); SKIP(capacity,11);
 SKIP(room,3); SKIP(error,EFAULT);
 #undef SKIP
 struct envelope invalid=ok;
 invalid.pack_invalid=1;
 invalid.valid=0;
 assert(query(&p,&v,invalid)==0);
 invalid.supported=0;
 assert(query(&p,&v,invalid)==0);
 invalid.valid=field;
 assert(query(&p,&v,invalid)==0);
 assert(query(NULL,&v,ok)==0 && query(&p,NULL,ok)==0);
 strcpy(p.p_name,"PosterBoardHelper"); assert(query(&p,&v,ok)==0);
 strcpy(p.p_name,"SpringBoard"); assert(query(&p,&v,ok)==0);
 strcpy(p.p_name,"PosterBoard"); v.kind=VREG; assert(query(&p,&v,ok)==0);
 v.kind=VDIR; v.mount=NULL; assert(query(&p,&v,ok)==0);
 v.mount=&m; m.f_mntonname="/"; assert(query(&p,&v,ok)==0);
 m.f_mntonname="/private/var/"; assert(query(&p,&v,ok)==0);
 m.f_mntonname="/private/var"; m.f_fstypename="hfs"; assert(query(&p,&v,ok)==0);
 m.f_fstypename="apfs";
 const char *bad[]={NULL,BASE "0",BASE "01",BASE "59/",BASE "59/X",BASE "59/Extensions/A",
    BASE "59/Database.sqlite3",BASE "59/GalleryCache2",BASE "4294967296",
    "/var/mobile/Containers/Data/Application/01234567-89ab-cdef-0123-456789abcdez/Library/Application Support/PRBPosterExtensionDataStore/59",
    "/private/var/mobile/Library/Application Support/PRBPosterExtensionDataStore/59"};
 for (unsigned i=0;i<sizeof(bad)/sizeof(*bad);++i) {
  v.path=bad[i]; assert(query(&p,&v,ok)==0);
 }
 for (unsigned i=0;i<PosterRoles;++i) assert(!poster_store_reply[i].state);
 char out[4096]={0}; size_t n=0;
 v.path=BASE "59";
 // Protected and read-only mounts are observed, never translated.
 mount_flags=MNT_CPROTECT; assert(query(&p,&v,ok)==0);
 mount_flags=MNT_RDONLY; assert(query(&p,&v,ok)==0);
 mount_flags=MNT_CPROTECT|MNT_RDONLY; assert(query(&p,&v,ok)==0);
 mount_flags=0; v.path=BASE "59/Extensions"; boot_value=NULL;
 assert(query(&p,&v,ok)==0);
 const char *off[]={"0","2","-1","","1x","10","11111111111111"};
 for (unsigned i=0;i<sizeof(off)/sizeof(*off);++i) {
  boot_value=off[i]; assert(query(&p,&v,ok)==0);
 }
 boot_value="1"; v.path=BASE "59/GalleryCache";
 assert(query(&p,&v,ok)==4);
 myron_log_poster_attrs(out,sizeof(out),&n);
 assert(strstr(out,"directory version reply]\nstore_version=59\nnative_class=0\neffective_class=0\nmnt_cprotect=1\nmnt_readonly=0\ndir_class_opt_in=1\n"));
 assert(strstr(out,"directory Extensions reply]\nstore_version=59\nnative_class=0\neffective_class=0\nmnt_cprotect=0\nmnt_readonly=0\ndir_class_opt_in=0\n"));
 assert(strstr(out,"directory GalleryCache reply]\nstore_version=59\nnative_class=0\neffective_class=4\nmnt_cprotect=0\nmnt_readonly=0\ndir_class_opt_in=1\n"));
 assert(!strstr(out,"01234567") && !strstr(out,"/var") && !strstr(out,"PRBPoster"));
 // Further replies keep working after the observation slots have filled.
 const char *good[]={BASE "59",BASE "59/Extensions",BASE "59/GalleryCache",&(BASE "59")[8]};
 for (unsigned i=0;i<sizeof(good)/sizeof(*good);++i) {
  v.path=good[i]; assert(query(&p,&v,ok)==4);
  struct envelope legacy=ok; legacy.return_valid=0; assert(query(&p,&v,legacy)==4);
  struct envelope valid=ok; valid.pack_invalid=1; assert(query(&p,&v,valid)==4);
  const unsigned classes[]={1,2,3,4,5,6,7,8,0xffffffffu};
  for (unsigned j=0;j<sizeof(classes)/sizeof(*classes);++j) {
   struct envelope unchanged=ok; unchanged.native=classes[j];
   assert(query(&p,&v,unchanged)==unchanged.native);
  }
 }
 assert(poster_store_reply[0].cprotect==1 && !poster_store_reply[1].opt_in);
 int32_t ret=-123;
 for (unsigned i=0;i<sizeof(good)/sizeof(*good);++i) {
  v.path=good[i]; ret=-123;
  assert(descriptor_class(p,&v,0,1,EACCES,&ret)==EACCES && ret==-123);
  assert(descriptor_class(p,&v,0,0,0,&ret)==ENOTSUP && ret==-123);
  assert(!descriptor_class(p,&v,0,1,0,&ret) && ret==4);
  for (unsigned c=1;c<=7;++c) assert(!descriptor_class(p,&v,c,1,0,&ret) && ret==(int32_t)c);
 }
 v.path=BASE "59"; mount_flags=MNT_CPROTECT;
 assert(!descriptor_class(p,&v,0,1,0,&ret) && !ret);
 mount_flags=MNT_RDONLY; assert(!descriptor_class(p,&v,0,1,0,&ret) && !ret);
 mount_flags=0; boot_value=NULL; assert(!descriptor_class(p,&v,0,1,0,&ret) && !ret);
 n=0; myron_log_poster_attrs(out,sizeof(out),&n);
 assert(strstr(out,"fcntl_dir_reads=19\n") && strstr(out,"fcntl_dir_reads=8\n"));
 boot_value="1"; strcpy(p.p_name,"SpringBoard"); assert(!descriptor_class(p,&v,0,1,0,&ret) && !ret);
 strcpy(p.p_name,"PosterBoard"); v.kind=VREG; assert(!descriptor_class(p,&v,0,1,0,&ret) && !ret);
 v.kind=VDIR; v.path=BASE "59/other";
 assert(!descriptor_class(p,&v,0,1,0,&ret) && !ret && poster_fcntl_replies[0]==19);

 // #233 created db/WAL/SHM pairs in 60 and 61, but their records were
 // regular files. Never apply the directory matcher to a regular vnode.
 #define DATABASE "PBFPosterExtensionDataStoreSQLiteDatabase.sqlite3"
 const char *files[]={BASE "60/" DATABASE,BASE "61/" DATABASE "-wal",
                      BASE "61/" DATABASE "-shm",&(BASE "61/" DATABASE "-journal")[8]};
 struct envelope file=ok; file.kind=VREG;
 v.kind=VREG; v.path=files[0];
 #define NO_FILE(member,arg) do { struct envelope e=file; e.member=(arg); assert(query(&p,&v,e)==0); } while(0)
 NO_FILE(bulk,1); NO_FILE(kind,VDIR); NO_FILE(user,0); NO_FILE(active,0);
 NO_FILE(supported,0); NO_FILE(requested,ATTR_CMN_USERACCESS); NO_FILE(capacity,11);
 NO_FILE(room,3); NO_FILE(error,EFAULT);
 #undef NO_FILE
 invalid.kind=VREG; assert(query(&p,&v,invalid)==0);
 for (unsigned i=PosterRoles;i<PosterReplySlots;++i) assert(!poster_store_reply[i].state);
 for (unsigned i=0;i<sizeof(files)/sizeof(*files);++i) {
  v.path=files[i]; ret=-123;
  assert(query(&p,&v,file)==4);
  assert(descriptor_class(p,&v,0,1,EACCES,&ret)==EACCES && ret==-123);
  assert(descriptor_class(p,&v,0,0,0,&ret)==ENOTSUP && ret==-123);
  assert(!descriptor_class(p,&v,0,1,0,&ret) && ret==4);
  for (unsigned c=1;c<=7;++c) {
   struct envelope nonzero=file; nonzero.native=c;
   assert(query(&p,&v,nonzero)==c);
   assert(!descriptor_class(p,&v,c,1,0,&ret) && ret==(int32_t)c);
  }
  assert(poster_store_reply[PosterRoles+i].state==2);
  assert(poster_store_reply[PosterRoles+i].version==(i ? 61u : 60u));
 }
 n=0; myron_log_poster_attrs(out,sizeof(out),&n);
 assert(strstr(out,"sqlite db reply]\nstore_version=60\nnative_class=0\neffective_class=4\n"));
 assert(strstr(out,"sqlite wal reply]") && strstr(out,"sqlite shm reply]") && strstr(out,"sqlite journal reply]"));
 assert(strstr(out,"fcntl_file_reads=8\n") && !strstr(out,DATABASE) && !strstr(out,"01234567"));
 v.path=files[0];
 #define KEEP_ZERO() do { assert(query(&p,&v,file)==0); assert(!descriptor_class(p,&v,0,1,0,&ret) && !ret); } while(0)
 mount_flags=MNT_RDONLY; KEEP_ZERO();
 mount_flags=MNT_CPROTECT; KEEP_ZERO();
 mount_flags=0; boot_value=NULL; KEEP_ZERO();
 boot_value="1"; strcpy(p.p_name,"SpringBoard"); KEEP_ZERO();
 strcpy(p.p_name,"PosterBoard"); m.f_mntonname="/"; KEEP_ZERO();
 m.f_mntonname="/private/var"; m.f_fstypename="hfs"; KEEP_ZERO();
 m.f_fstypename="apfs"; v.kind=VDIR; KEEP_ZERO();
 v.kind=5; KEEP_ZERO(); v.kind=VREG;
 const char *other[]={BASE "59",BASE "60/Extensions",BASE "61/GalleryCache",
    BASE "60/Extensions/" DATABASE,BASE "61/GalleryCache/" DATABASE "-wal",
    BASE "61/other.sqlite3",BASE "61/" DATABASE "-wal.bak",BASE "61/" DATABASE "/foo",
    BASE "061/" DATABASE, BASE "61/" DATABASE "-shm2",BASE "61/" DATABASE "-x",
    BASE "4294967296/" DATABASE,NULL};
 for (unsigned i=0;i<sizeof(other)/sizeof(*other);++i) { v.path=other[i]; KEEP_ZERO(); }
 v.path=STORE_BASE; KEEP_ZERO();
 v.kind=VDIR;
 assert(query(&p,&v,ok)==4);
 assert(!descriptor_class(p,&v,0,1,0,&ret) && ret==4);
 assert(!descriptor_class(p,&v,2,1,0,&ret) && ret==2);
 unsigned version=123;
 assert(poster_role(v.path,&version)==-1 && version==0);
 n=0; myron_log_poster_attrs(out,sizeof(out),&n);
 assert(strstr(out,"directory store_root reply]\nstore_version=0\nnative_class=0\neffective_class=4\n"));
 mount_flags=MNT_CPROTECT; assert(query(&p,&v,ok)==0);
 mount_flags=0;
 v.path=BASE; assert(query(&p,&v,ok)==0);
 v.path=STORE_BASE "Backup"; assert(query(&p,&v,ok)==0);
 v.path=BASE "0"; assert(query(&p,&v,ok)==0);
 #undef KEEP_ZERO
 #undef DATABASE
}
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
 // Continue observing later versions and failed retries after all first
 // native answers are already occupied. A retry never erases a failure.
 assert(poster_masks[PosterReadable] == 0x41);
 assert(poster_masks[PosterNoClassAttr] == 2 && poster_masks[PosterNoAccessAttr] == 2);
 dir.name="Extensions"; dir.path=BASE "61/Extensions";
 myron_poster_attr_observe(&proc,&dir,both,both,0,3,0);
 myron_poster_attr_observe(&proc,&dir,both,both,0,7,0);
 assert(poster_masks[PosterReadable] == 0x241 && poster_masks[PosterNoRead] == 0x200);
 assert(poster_masks[PosterClassD] == 0); // native value alone is not the packed reply
 dir.path=BASE "58/Extensions"; myron_poster_attr_observe(&proc,&dir,both,0,0,0,13);
 dir.path=BASE "62/Extensions"; myron_poster_attr_observe(&proc,&dir,both,0,0,0,13);
 assert(poster_masks[PosterNoClassAttr] == 2 && poster_masks[PosterNoAccessAttr] == 2);
 dir.name="59"; dir.path=BASE "59";
 test_replies();
 // Main DB in 60. Exclude the three companion files, the root and all
 // failed copyouts. Attrlist and descriptor replies have distinct masks.
 assert((poster_masks[PosterClassD] & 0xff0) == 0x80);
 assert((poster_masks[PosterFdD] & 0xff0) == 0x80);
 assert((poster_masks[PosterOtherClass] & 0xff0) == 0x80);
 assert((poster_masks[PosterFdOther] & 0xff0) == 0x80);
 myron_poster_store_reply(4,61,0,4,0,0,1,0);
 myron_poster_store_reply(4,59,0,4,0,0,1,0);
 assert((poster_masks[PosterClassD] & 0xff8) == 0x880);
 assert((poster_masks[PosterFdD] & 0xff8) == 0x80);
 n=0; myron_log_poster_attrs(out,sizeof(out),&n);
 assert(strstr(out,"poster_readable=577\n") && strstr(out,"poster_no_read=512\n"));
 assert(!strstr(out,"01234567") && !strstr(out,"/var"));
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
 // Combine zero, D and out-of-range active values. Neither the absent
 // attribute nor an error may add a class to the success mask.
 struct componentname sidecar={"test.sqlite-wal",15,ISLASTCN};
 myron_observe_poster_io(&proc,&dir,&sidecar,3,1,0,0);
 myron_observe_poster_io(&proc,&dir,&sidecar,3,1,4,0);
 myron_observe_poster_io(&proc,&dir,&sidecar,3,1,~0u,0);
 myron_observe_poster_io(&proc,&dir,&sidecar,3,0,2,0);
 myron_observe_poster_io(&proc,&dir,&sidecar,3,1,5,EACCES);
 myron_observe_poster_io(&proc,&dir,&sidecar,1,0,4,0);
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
 assert(strstr(out,"poster_open_attrs kind=store_db op=compound_create ok_active=1 class_mask=0x8\n"));
 assert(strstr(out,"poster_open_attrs kind=store_sidecar op=create ok_active=3 class_mask=0x80000011\n"));
 assert(strstr(out,"poster_open_attrs kind=store_sidecar op=compound_open ok_active=0 class_mask=0x0\n"));
 assert(strstr(out,"poster_class directory=version version=59 set_class=4 set_errno=0 get_errno=0 returned=1 read_class=0"));
 assert(!strstr(out,"test.sqlite") && !strstr(out,"Blue Light") && !strstr(out,"01234567"));
 // Database probes, attributes and the failed mkdir above do not count as directory lookups.
 assert(!strstr(out,"poster_lookup "));
 mount.f_mntonname="/private/var";
 strcpy(proc.p_name,"PosterBoard");
 struct vnode store_root={VDIR,"PRBPosterExtensionDataStore",
    "/private/var/mobile/Containers/Data/Application/01234567-89ab-cdef-0123-456789abcdef/Library/Application Support/PRBPosterExtensionDataStore",&mount};
 struct componentname ver59={"59",2,ISLASTCN}, ver61={"61",2,ISLASTCN};
 struct componentname ver57={"57",2,ISLASTCN}, missing={"782394",6,ISLASTCN};
 struct componentname ext={"Extensions",10,ISLASTCN};
 myron_poster_discovery(&proc,&store_root,&ver59,false,0);
 myron_poster_discovery(&proc,&store_root,&ver61,false,0);
 myron_poster_discovery(&proc,&store_root,&ver57,false,0);
 myron_poster_discovery(&proc,&store_root,&missing,false,ENOENT);
 myron_poster_discovery(&proc,&store_root,&missing,false,EACCES);
 myron_poster_discovery(&proc,&dir,&ext,false,0);
 myron_poster_discovery(&proc,&dir,&ext,false,ENOENT);
 myron_poster_discovery(&proc,&dir,&ext,false,ENOENT);
 myron_poster_discovery(&proc,&dir,&gallery,false,ENOENT);
 myron_poster_discovery(&proc,&dir,&gallery,false,EJUSTRETURN);
 n=0;myron_log_poster_io(out,sizeof(out),&n);
 assert(strstr(out,"poster_fs kind=store_directory op=lookup ok=4 failures=4 errno=2 "));
 assert(strstr(out,"poster_fs kind=store_directory op=lookup_error ok=0 failures=1 errno=13 "));
 assert(strstr(out,"poster_lookup directory=version ok=3 enoent=1 ok_min=57 ok_max=61\n"));
 assert(strstr(out,"poster_lookup directory=Extensions ok=1 enoent=2 ok_min=59 ok_max=59\n"));
 assert(strstr(out,"poster_lookup directory=GalleryCache ok=0 enoent=1 ok_min=0 ok_max=0\n"));
 myron_poster_discovery(&proc,&dir,&gallery,false,0);
 n=0;myron_log_poster_io(out,sizeof(out),&n);
 assert(strstr(out,"poster_lookup directory=GalleryCache ok=1 enoent=1 ok_min=59 ok_max=59\n"));
 assert(!strstr(out,"782394") && !strstr(out,"01234567") && !strstr(out,"PRBPoster") && !strstr(out,"/private/var"));
 // The sealed catalog can be opened without selecting a matching resource.
 #define STOCK_CATALOG "/Library/Wallpaper/Collections/iOS 17.wallpaperCollection"
 struct vnode defaults={VREG,"DefaultWallpapers~iphone.plist","/Library/Wallpaper/DefaultWallpapers~iphone.plist",&mount};
 struct vnode catalog={VREG,"WallpaperCollection.plist",STOCK_CATALOG "/WallpaperCollection.plist",&mount};
 struct vnode manifest={VDIR,"7565.wallpaper",STOCK_CATALOG "/Wallpapers/7565.wallpaper",&mount};
 struct componentname plist={"Wallpaper.plist",15,ISLASTCN};
 mount.f_mntonname="/";
 strcpy(proc.p_name,"CollectionsPoster");
 myron_observe_poster_io(&proc,&defaults,NULL,0,0,0,0);
 myron_observe_poster_io(&proc,&catalog,NULL,0,0,0,0);
 myron_observe_poster_io(&proc,&manifest,&plist,1,0,0,ENOENT);
 image.name="sample.heic";
 image.path=STOCK "7565.iOS_17_Background-414w-896h@2x~iphone.ca/assets/sample.heic";
 myron_observe_poster_io(&proc,&image,NULL,0,0,0,0);
 assert(poster_io[PosterBackgroundHeic][0].ok==1);
 assert(poster_io[PosterDefaults][0].ok==1 && poster_io[PosterCollection][0].ok==1);
 assert(poster_io[PosterManifest][1].failed==1 && poster_io[PosterManifest][1].first_errno==ENOENT);
 assert(poster_art_kind(STOCK_CATALOG "/Wallpapers/7565.wallpaper/tmp","Wallpaper.plist")==-1);
 assert(poster_art_kind("/Library/Wallpaper/Collections/.wallpaperCollection","WallpaperCollection.plist")==-1);
 assert(poster_art_kind(STOCK_CATALOG "/Wallpapers/.wallpaper","Wallpaper.plist")==-1);
 assert(poster_art_kind("/private/var/Library/Wallpaper","DefaultWallpapers~iphone.plist")==-1);
 strcpy(proc.p_name,"Preferences");
 myron_observe_poster_io(&proc,&defaults,NULL,0,0,0,0);
 assert(poster_io[PosterDefaults][0].ok==1);
 n=0;myron_log_poster_io(out,sizeof(out),&n);
 assert(strstr(out,"kind=stock_manifest op=compound_open ok=0 failures=1 errno=2 "));
 assert(!strstr(out,"sample.heic") && !strstr(out,"7565") && !strstr(out,"iOS 17"));
 // A phone-specific index lookup can fail before open, then fall back to
 // the generic index. The collection's own manifest is a different file.
 memset(poster_io,0,sizeof(poster_io));
 memset(poster_lookup,0,sizeof(poster_lookup));
 struct vnode indexes={VDIR,"Collections","/Library/Wallpaper/Collections",&mount};
 struct vnode wallroot={VDIR,"Wallpaper","/Library/Wallpaper",&mount};
 struct componentname phone={"Collections~iphone.plist+tail",sizeof("Collections~iphone.plist")-1,ISLASTCN};
 struct componentname generic={"Collections.plist",sizeof("Collections.plist")-1,ISLASTCN};
 struct componentname ipad={"Collections~ipad.plist",sizeof("Collections~ipad.plist")-1,ISLASTCN};
 myron_poster_discovery(&proc,&indexes,&phone,false,ENOENT); // unrelated client
 strcpy(proc.p_name,"CollectionsPoster");
 myron_poster_discovery(&proc,&indexes,&ipad,false,ENOENT);
 myron_poster_discovery(&proc,&indexes,&phone,true,EACCES);
 myron_poster_discovery(&proc,&indexes,&phone,false,EKEEPLOOKING);
 myron_poster_discovery(&proc,&wallroot,&phone,false,ENOENT);
 assert(!poster_io[PosterCollectionsPhone][6].failed);
 myron_poster_discovery(&proc,&indexes,&phone,false,ENOENT);
 myron_poster_discovery(&proc,&indexes,&phone,false,EACCES);
 myron_poster_discovery(&proc,&indexes,&generic,false,0);
 myron_observe_poster_io(&proc,&indexes,&generic,1,0,0,0);
 assert(poster_io[PosterCollectionsPhone][6].failed==1 && poster_io[PosterCollectionsPhone][6].first_errno==ENOENT);
 assert(poster_io[PosterCollectionsPhone][7].failed==1 && poster_io[PosterCollectionsPhone][7].first_errno==EACCES);
 assert(poster_io[PosterCollectionsGeneric][6].ok==1 && poster_io[PosterCollectionsGeneric][1].ok==1);
 assert(!poster_io[PosterCollection][6].failed && !poster_io[PosterCollectionsPhone][9].failed);
 mount.f_mntonname="/private/var";
 strcpy(proc.p_name,"PosterBoard");
 myron_poster_discovery(&proc,&dir,&phone,false,ENOENT);
 assert(!poster_io[PosterStoreOther][6].failed);
 mount.f_mntonname="/";
 struct componentname rootfiles[]={
    {"DefaultWallpapers.plist",sizeof("DefaultWallpapers.plist")-1,ISLASTCN},
    {"DefaultWallpapers~iphone.plist",sizeof("DefaultWallpapers~iphone.plist")-1,ISLASTCN},
    {"Wallpapers.plist",sizeof("Wallpapers.plist")-1,ISLASTCN},
    {"Wallpapers~iphone.plist",sizeof("Wallpapers~iphone.plist")-1,ISLASTCN}};
 const unsigned kinds[]={PosterDefaultsGeneric,PosterDefaults,PosterWallpapersGeneric,PosterWallpapersPhone};
 for (unsigned i=0;i<4;++i) {
    myron_poster_discovery(&proc,&wallroot,&rootfiles[i],false,0);
    assert(poster_io[kinds[i]][6].ok==1);
 }
 n=0;myron_log_poster_io(out,sizeof(out),&n);
 assert(strstr(out,"kind=stock_collections_phone op=lookup ok=0 failures=1 errno=2 "));
 assert(strstr(out,"kind=stock_collections_generic op=compound_open ok=1 failures=0 errno=0 "));
 assert(!strstr(out,".plist") && !strstr(out,"/Library") && !strstr(out,"poster_lookup "));
 // A bindfs open may also reach the backing APFS vnode. Check both
 // channels independently. Installs and failed reads confer no reader bit.
 memset(poster_io,0,sizeof(poster_io));
 memset(poster_art_reads,0,sizeof(poster_art_reads));
 #define WP_BG STOCK "7565.iOS_17_Background-414w-896h@2x~iphone.ca"
 #define WP_FG STOCK "7565.iOS_17_Floating-414w-896h@2x~iphone.ca"
 #define WP_STORE "/var/ngpu/myron-wallpaper-01ab23cd45ef6789"
 mount.f_fstypename="bindfs";
 mount.f_mntonname=WP_BG;
 mount_flags=MNT_RDONLY;
 struct vnode upper={VREG,"myron-00.png",WP_BG "/myron-00.png",&mount};
 strcpy(proc.p_name,"launchd");
 myron_observe_poster_io(&proc,&upper,NULL,0,0,0,0);
 strcpy(proc.p_name,"MercuryPosterExtens");
 myron_observe_poster_io(&proc,&upper,NULL,0,0,0,EACCES);
 assert(!poster_art_reads[PosterBackgroundPng] && poster_io[PosterBackgroundPng][0].failed==1);
 myron_observe_poster_io(&proc,&upper,NULL,0,0,0,0);
 assert(poster_art_reads[PosterBackgroundPng]==(8u | 1u<<16));
 strcpy(proc.p_name,"SpringBoard");
 myron_observe_poster_io(&proc,&upper,NULL,0,0,0,0);
 assert(poster_art_reads[PosterBackgroundPng]==(10u | 1u<<16));
 struct componentname numbered={"myron-01.png+tail",12,ISLASTCN};
 struct vnode anim={VDIR,"demo.ca",WP_BG,&mount};
 myron_observe_poster_io(&proc,&anim,&numbered,1,0,0,0);
 assert(poster_art_reads[PosterBackgroundPng]==(10u | 3u<<16));
 numbered.cn_nameptr="myron-02.png";
 myron_observe_poster_io(&proc,&anim,&numbered,1,0,0,0);
 assert(poster_io[PosterBackgroundPng][1].ok==1);
 numbered.cn_nameptr="myron-10.png";
 mount.f_mntonname=WP_FG;
 anim.path=WP_FG;
 myron_observe_poster_io(&proc,&anim,&numbered,1,0,0,0);
 assert(poster_art_reads[PosterFloatingPng]==(2u | 1u<<26));
 assert(poster_art_kind(WP_FG,"myron-11.png")==-1);
 assert(poster_art_kind(WP_FG,"myron-00.jpg")==-1);
 assert(poster_art_kind(WP_FG,"myron--1.png")==-1);
 assert(poster_art_kind(WP_FG,"myron-")==-1);
 assert(poster_art_kind(WP_FG "/assets","myron-01.png")==-1);
 assert(poster_art_kind(WP_FG "x","myron-01.png")==-1);
 mount_flags=0;
 myron_observe_poster_io(&proc,&anim,&numbered,1,0,0,0);
 mount_flags=MNT_RDONLY;
 mount.f_mntonname="/System/Library/Extensions";
 myron_observe_poster_io(&proc,&anim,&numbered,1,0,0,0);
 assert(poster_io[PosterFloatingPng][1].ok==1);
 mount.f_mntonname="/private/var";
 mount.f_fstypename="apfs";
 mount_flags=0;
 strcpy(proc.p_name,"backboardd");
 anim.path="/private" WP_STORE "/F";
 myron_observe_poster_io(&proc,&anim,&numbered,1,0,0,0);
 assert(poster_art_reads[PosterBackingFloatingPng]==(4u | 1u<<26));
 assert(poster_art_reads[PosterFloatingPng]==(2u | 1u<<26));
 struct vnode backing={VREG,"main.caml",WP_STORE "/B/main.caml",&mount};
 strcpy(proc.p_name,"PosterBoard");
 myron_observe_poster_io(&proc,&backing,NULL,0,0,0,0);
 assert(poster_art_reads[PosterBackingBackgroundCaml]==1u);
 assert(!poster_art_reads[PosterBackgroundCaml]);
 strcpy(proc.p_name,"CollectionsPosterExtension");
 backing.path=WP_STORE "/F/main.caml";
 myron_observe_poster_io(&proc,&backing,NULL,0,0,0,0);
 assert(poster_art_reads[PosterBackingFloatingCaml]==32u);
 assert(poster_backing_kind(WP_STORE "/F","main.caml")==PosterBackingFloatingCaml);
 assert(poster_backing_kind(WP_STORE "/B","myron-01.png")==PosterBackingBackgroundPng);
 assert(poster_backing_kind(WP_STORE "/F","myron-11.png")==-1);
 assert(poster_backing_kind(WP_STORE "/B/other","myron-00.png")==-1);
 assert(poster_backing_kind(WP_STORE "/other","myron-01.png")==-1);
 assert(poster_backing_kind("/var/ngpu/myron-wallpaper-01ab23cd45ef678Z/B","main.caml")==-1);
 assert(poster_backing_kind("/var/ngpu/myron-wallpaper-0/B","main.caml")==-1);
 assert(poster_backing_kind("/var/mobile/Media/DCIM","myron-00.png")==-1);
 n=0;myron_log_poster_io(out,sizeof(out),&n);
 assert(strstr(out,"poster_art kind=background_png readers=0xa png_mask=0x3\n"));
 assert(strstr(out,"poster_art kind=floating_png readers=0x2 png_mask=0x400\n"));
 assert(strstr(out,"poster_art kind=backing_floating_png readers=0x4 png_mask=0x400\n"));
 assert(strstr(out,"poster_art kind=backing_background_caml readers=0x1 png_mask=0x0\n"));
 assert(strstr(out,"poster_art kind=backing_floating_caml readers=0x20 png_mask=0x0\n"));
 assert(!strstr(out,"myron-") && !strstr(out,"01ab23") && !strstr(out,".png") &&
        !strstr(out,"Mercury") && !strstr(out,"/Library"));
 // An installed default is independent of the actual surface producer.
 memset(poster_io,0,sizeof(poster_io));
 memset(poster_art_reads,0,sizeof(poster_art_reads));
 mount.f_mntonname="/";
 struct vnode alt={VREG,"main.caml",STOCK_CATALOG "/Wallpapers/9999.wallpaper/Other.ca/main.caml",&mount};
 strcpy(proc.p_name,"SBRendererServiceX");
 myron_observe_poster_io(&proc,&alt,NULL,0,0,0,0);
 assert(!poster_io[PosterOtherCaml][0].ok);
 strcpy(proc.p_name,"SBRendererService");
 myron_observe_poster_io(&proc,&alt,NULL,0,0,0,0);
 assert(poster_io[PosterOtherCaml][0].ok==1 && poster_art_reads[PosterOtherCaml]==64u);
 assert(poster_art_kind(STOCK_CATALOG "/Wallpapers/9999.wallpaper/Other.ca/sub","main.caml")==-1);
 mount.f_mntonname="/private/var";
 #define EXT_ROOT BASE "42/Extensions/"
 struct vnode mercuryDir={VDIR,"3",EXT_ROOT "com.apple.MercuryPoster/configurations/demo/versions/3",&mount};
 #define SNAP_LOCK "RuntimeSnapshot-synthetic-lock.atx"
 #define SNAP_HOME "RuntimeSnapshot-synthetic-home.atx"
 struct componentname snap={SNAP_LOCK "+tail",sizeof(SNAP_LOCK)-1,ISLASTCN};
 strcpy(proc.p_name,"MercuryPosterExtension");
 myron_observe_poster_io(&proc,&mercuryDir,&snap,1,0,0,EACCES);
 assert(!poster_art_reads[PosterMercuryLock] && poster_io[PosterMercuryLock][1].failed==1);
 myron_observe_poster_io(&proc,&mercuryDir,&snap,1,0,0,0);
 assert(poster_art_reads[PosterMercuryLock]==8u && !poster_art_reads[PosterMercuryHome]);
 snap.cn_nameptr=SNAP_HOME;snap.cn_namelen=sizeof(SNAP_HOME)-1;
 myron_observe_poster_io(&proc,&mercuryDir,&snap,1,0,0,0);
 assert(poster_art_reads[PosterMercuryHome]==8u);
 assert(poster_extension_kind("/var/mobile/Media/DCIM",SNAP_HOME)==-1);
 assert(poster_extension_kind(EXT_ROOT "com.apple.MercuryPosterX/versions/3",SNAP_HOME)==-1);
 assert(poster_extension_kind(mercuryDir.path,"RuntimeSnapshot--home.atx")==-1);
 struct vnode custom={VREG,"main.caml",EXT_ROOT "com.apple.WallpaperKit.CollectionsPoster/demo/wallpaper.ca/main.caml",&mount};
 strcpy(proc.p_name,"CollectionsPoster");
 myron_observe_poster_io(&proc,&custom,NULL,0,0,0,0);
 assert(poster_art_reads[PosterCollectionsCaml]==32u);
 n=0;myron_log_poster_io(out,sizeof(out),&n);
 assert(strstr(out,"poster_art kind=other_caml readers=0x40 png_mask=0x0\n"));
 assert(strstr(out,"poster_art kind=mercury_lock readers=0x8 png_mask=0x0\n"));
 assert(strstr(out,"poster_art kind=mercury_home readers=0x8 png_mask=0x0\n"));
 assert(!strstr(out,"Other.ca") && !strstr(out,"synthetic") && !strstr(out,"SBRenderer") && !strstr(out,"/Library"));
 return 0;
}
''')
        binary = root / "observed"
        subprocess.run([options.cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-I",
                        str((options.device / "package").resolve()), str(source), "-o", str(binary)], check=True)
        subprocess.run([str(binary)], check=True)

if __name__ == "__main__":
    main()
