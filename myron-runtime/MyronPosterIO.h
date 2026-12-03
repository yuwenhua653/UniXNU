// SPDX-License-Identifier: MIT
// Called after the filesystem has made its decision. Keep only counts, class
// and a first native errno. Names, pictures and database contents never enter the log.
extern int snprintf(char *, size_t, const char *, ...);
enum { PosterStoreDb, PosterStoreSidecar, PosterStoreOther, PosterStoreDir,
       PosterBackgroundCaml, PosterFloatingCaml, PosterBackgroundHeic, PosterFloatingHeic, PosterIOKinds };
enum { PosterIOOps = 5 };
static struct {
    unsigned ok, failed, first_errno, class_seen, first_error_class, class_on_error;
} poster_io[PosterIOKinds][PosterIOOps];
static int poster_ends(const char *s,const char *suffix) {
    size_t n=strlen(s), k=strlen(suffix);
    return n>=k && !strcmp(s+n-k,suffix);
}

static int poster_art_kind(const char *parent,const char *leaf) {
    const char *p=poster_after(parent,"/Library/Wallpaper/Collections/");
    if (!p) return -1;
    const char *end=strchr(p,'/');
    static const char collection[]=".wallpaperCollection", wallpaper[]=".wallpaper";
    if (!end || (size_t)(end-p)<=sizeof(collection)-1 ||
        memcmp(end-(sizeof(collection)-1),collection,sizeof(collection)-1)) return -1;
    p=poster_after(end,"/Wallpapers/");
    if (!p || !(end=strchr(p,'/')) || (size_t)(end-p)<=sizeof(wallpaper)-1 ||
        memcmp(end-(sizeof(wallpaper)-1),wallpaper,sizeof(wallpaper)-1)) return -1;
    const char *rest=poster_after(end+1,"7565.iOS_17_Background-414w-896h@2x~iphone.ca");
    int floating=!rest;
    if (floating) rest=poster_after(end+1,"7565.iOS_17_Floating-414w-896h@2x~iphone.ca");
    if (!rest) return -1;
    if (!*rest && !strcmp(leaf,"main.caml")) return floating?PosterFloatingCaml:PosterBackgroundCaml;
    if (strcmp(rest,"/assets") || !poster_ends(leaf,".HEIC")) return -1;
    return floating?PosterFloatingHeic:PosterBackgroundHeic;
}

void myron_poster_io_record(const char *parent,const char *leaf,unsigned data,unsigned op,
                            unsigned error,unsigned requested,unsigned value) {
    if (op>=PosterIOOps || !*leaf || strchr(leaf,'/')) return;
    int kind;
    unsigned version=0;
    if (data) {
        int role=poster_role(parent,&version);
        if (op==4 && (role<0 || role==0)) {
            // A setattr on the version directory has the datastore as parent.
            char whole[320];
            int n=snprintf(whole,sizeof(whole),"%s/%s",parent,leaf);
            if (n>0 && (size_t)n<sizeof(whole) && poster_role(whole,&version)>=0) kind=PosterStoreDir;
            else if (role<0) return;
            else kind=PosterStoreOther;
        } else {
            if (role!=0) return;
            kind=PosterStoreOther;
        }
        if (kind!=PosterStoreDir) {
            if (poster_ends(leaf,".db") || poster_ends(leaf,".sqlite") || poster_ends(leaf,".sqlite3"))
                kind=PosterStoreDb;
            else if (poster_ends(leaf,"-wal") || poster_ends(leaf,"-shm") || poster_ends(leaf,"-journal"))
                kind=PosterStoreSidecar;
            else if (!strcmp(leaf,"Extensions") || !strcmp(leaf,"GalleryCache")) return;
        }
    } else {
        kind=poster_art_kind(parent,leaf);
        if (kind<0) return;
    }
    if (!error) {
        __atomic_fetch_add(&poster_io[kind][op].ok,1,__ATOMIC_RELAXED);
        return;
    }
    __atomic_fetch_add(&poster_io[kind][op].failed,1,__ATOMIC_RELAXED);
    unsigned empty=0;
    if (__atomic_compare_exchange_n(&poster_io[kind][op].class_seen,&empty,1,0,
                                    __ATOMIC_RELAXED,__ATOMIC_RELAXED)) {
        poster_io[kind][op].first_errno=error;
        poster_io[kind][op].first_error_class=value;
        poster_io[kind][op].class_on_error=!!requested;
        __atomic_store_n(&poster_io[kind][op].class_seen,2,__ATOMIC_RELEASE);
    }
}
static void myron_log_poster_io(char *out,size_t cap,size_t *at) {
    static const char *const kinds[]={"store_db","store_sidecar","store_other","store_directory",
                                     "background_caml","floating_caml","background_heic","floating_heic"};
    static const char *const ops[]={"open","compound_open","compound_create","create","set_protection"};
    for (unsigned k=0;k<PosterIOKinds;++k) for (unsigned op=0;op<PosterIOOps;++op) {
        unsigned ok=__atomic_load_n(&poster_io[k][op].ok,__ATOMIC_RELAXED);
        unsigned failed=__atomic_load_n(&poster_io[k][op].failed,__ATOMIC_RELAXED);
        if (!ok && !failed) continue;
        unsigned witnessed=__atomic_load_n(&poster_io[k][op].class_seen,__ATOMIC_ACQUIRE)==2;
        char line[172];
        snprintf(line,sizeof(line),"poster_fs kind=%s op=%s ok=%u failures=%u errno=%u class_requested=%u class=%u\n",
                 kinds[k],ops[op],ok,failed,witnessed?poster_io[k][op].first_errno:0,
                 witnessed?poster_io[k][op].class_on_error:0,witnessed?poster_io[k][op].first_error_class:0);
        log_text(out,cap,at,line);
    }
}
