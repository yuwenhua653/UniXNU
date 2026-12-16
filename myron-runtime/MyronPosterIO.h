// SPDX-License-Identifier: MIT
// Called after the filesystem has made its decision. Keep only counts, class
// and a first native errno. Names, pictures and database contents never enter the log.
#ifndef snprintf
extern int snprintf(char *, size_t, const char *, ...);
#endif
enum { PosterStoreDb, PosterStoreSidecar, PosterStoreOther, PosterStoreDir,
       PosterBackgroundCaml, PosterFloatingCaml, PosterBackgroundHeic, PosterFloatingHeic,
       PosterDefaults, PosterCollection, PosterManifest, PosterDefaultsGeneric,
       PosterCollectionsPhone, PosterCollectionsGeneric, PosterWallpapersPhone,
       PosterWallpapersGeneric, PosterBackgroundPng, PosterFloatingPng,
       PosterBackingBackgroundCaml, PosterBackingFloatingCaml,
       PosterBackingBackgroundPng, PosterBackingFloatingPng,
       PosterOtherCaml, PosterMercuryLock, PosterMercuryHome, PosterCollectionsCaml, PosterIOKinds };
// Upper and backing vnode opens may describe a single read. Never sum
// them. Low bits mark clients with a successful open. Bits 16..26 cover
// the two or eleven known PNG indices, independent of retries per image.
static unsigned poster_art_reads[PosterIOKinds];
enum { PosterIOOps = 10 };
static struct {
    unsigned ok, failed, first_errno, class_seen, first_error_class, class_on_error;
} poster_io[PosterIOKinds][PosterIOOps];
// The existing class fields describe the first failure only. Count active
// class attributes seen after successful open/create operations separately.
// Bit 0 means an explicit zero, not a missing attribute. Bit 31 groups
// unexpected values. Do not interpret a post-VNOP value as an on-disk class.
static struct {
    unsigned active, classes;
} poster_open_attrs[PosterStoreSidecar+1][4];
static struct {
    unsigned state, version, generation, read_error, returned, read_class;
    uintptr_t vnode_token;
} poster_roundtrip[PosterRoles];
static unsigned poster_waiting;

// myron_poster_discovery assigns op 6 only to success and ENOENT. Other
// lookup errors remain in op 7. Keep no attempted names or failed versions.
static struct {
    unsigned ok, enoent, low, high;
} poster_lookup[PosterRoles];

static void poster_note_lookup(unsigned role,unsigned version,unsigned error) {
    if (error) {
        __atomic_fetch_add(&poster_lookup[role].enoent,1,__ATOMIC_RELAXED);
        return;
    }
    // A valid version is positive. Zero means no successful lookup yet.
    unsigned low=__atomic_load_n(&poster_lookup[role].low,__ATOMIC_RELAXED);
    while ((!low || version<low) &&
           !__atomic_compare_exchange_n(&poster_lookup[role].low,&low,version,0,
                                        __ATOMIC_RELAXED,__ATOMIC_RELAXED)) {}
    unsigned high=__atomic_load_n(&poster_lookup[role].high,__ATOMIC_RELAXED);
    while (version>high &&
           !__atomic_compare_exchange_n(&poster_lookup[role].high,&high,version,0,
                                        __ATOMIC_RELAXED,__ATOMIC_RELAXED)) {}
    __atomic_fetch_add(&poster_lookup[role].ok,1,__ATOMIC_RELEASE);
}

unsigned myron_poster_waiting_read(void) {
    return __atomic_load_n(&poster_waiting,__ATOMIC_ACQUIRE);
}

static void poster_pair_attribute(unsigned role,unsigned version,unsigned op,unsigned error,
                                  unsigned flag,unsigned value,uintptr_t token,unsigned generation) {
    unsigned expected=0, bit=1u<<role;
    if (op==4 && !error && flag && value==4 &&
        __atomic_compare_exchange_n(&poster_roundtrip[role].state,&expected,1,0,
                                    __ATOMIC_RELAXED,__ATOMIC_RELAXED)) {
        poster_roundtrip[role].version=version;
        poster_roundtrip[role].vnode_token=token;
        poster_roundtrip[role].generation=generation;
        __atomic_fetch_or(&poster_waiting,bit,__ATOMIC_RELEASE);
        __atomic_store_n(&poster_roundtrip[role].state,2,__ATOMIC_RELEASE);
        return;
    }
    expected=2;
    if (op!=5 || __atomic_load_n(&poster_roundtrip[role].state,__ATOMIC_ACQUIRE)!=2 ||
        poster_roundtrip[role].vnode_token!=token || poster_roundtrip[role].generation!=generation ||
        poster_roundtrip[role].version!=version ||
        !__atomic_compare_exchange_n(&poster_roundtrip[role].state,&expected,3,0,
                                     __ATOMIC_ACQUIRE,__ATOMIC_RELAXED)) return;
    poster_roundtrip[role].read_error=error;
    poster_roundtrip[role].returned=!error && flag;
    poster_roundtrip[role].read_class=value;
    __atomic_store_n(&poster_roundtrip[role].state,4,__ATOMIC_RELEASE);
    __atomic_fetch_and(&poster_waiting,~bit,__ATOMIC_RELEASE);
}
static int poster_ends(const char *s,const char *suffix) {
    size_t n=strlen(s), k=strlen(suffix);
    return n>=k && !strcmp(s+n-k,suffix);
}

static int poster_png_index(const char *leaf,int floating) {
    const char *digits=poster_after(leaf,"myron-");
    if (!digits || digits[0]<'0' || digits[0]>'9' ||
        digits[1]<'0' || digits[1]>'9' || strcmp(digits+2,".png")) return -1;
    int index=(digits[0]-'0')*10+(digits[1]-'0');
    return index<(floating?11:2)?index:-1;
}

static int poster_backing_kind(const char *parent,const char *leaf) {
    const char *p=poster_after(parent,"/private/var/");
    if (!p) p=poster_after(parent,"/var/");
    if (!p || !(p=poster_after(p,"ngpu/myron-wallpaper-"))) return -1;
    for (unsigned i=0;i<16;++i) {
        char c=*p++;
        if (!(c>='0' && c<='9') && !(c>='a' && c<='f')) return -1;
    }
    int floating=!strcmp(p,"/F");
    if (!floating && strcmp(p,"/B")) return -1;
    if (!strcmp(leaf,"main.caml")) return floating?PosterBackingFloatingCaml:PosterBackingBackgroundCaml;
    if (poster_png_index(leaf,floating)<0) return -1;
    return floating?PosterBackingFloatingPng:PosterBackingBackgroundPng;
}

static int poster_art_kind(const char *parent,const char *leaf) {
    // Match only the stock catalog layout. A wallpaper manifest may be
    // enumerated without a renderer ever opening either selected animation.
    if (!strcmp(parent,"/Library/Wallpaper")) {
        if (!strcmp(leaf,"DefaultWallpapers~iphone.plist")) return PosterDefaults;
        if (!strcmp(leaf,"DefaultWallpapers.plist")) return PosterDefaultsGeneric;
        if (!strcmp(leaf,"Wallpapers~iphone.plist")) return PosterWallpapersPhone;
        if (!strcmp(leaf,"Wallpapers.plist")) return PosterWallpapersGeneric;
        return -1;
    }
    if (!strcmp(parent,"/Library/Wallpaper/Collections")) {
        if (!strcmp(leaf,"Collections~iphone.plist")) return PosterCollectionsPhone;
        if (!strcmp(leaf,"Collections.plist")) return PosterCollectionsGeneric;
        return -1;
    }
    const char *p=poster_after(parent,"/Library/Wallpaper/Collections/");
    if (!p) return -1;
    const char *end=strchr(p,'/');
    static const char collection[]=".wallpaperCollection", wallpaper[]=".wallpaper";
    if (!end) return strlen(p)>sizeof(collection)-1 && poster_ends(p,collection) &&
        !strcmp(leaf,"WallpaperCollection.plist") ? PosterCollection : -1;
    if ((size_t)(end-p)<=sizeof(collection)-1 ||
        memcmp(end-(sizeof(collection)-1),collection,sizeof(collection)-1)) return -1;
    p=poster_after(end,"/Wallpapers/");
    if (!p) return -1;
    end=strchr(p,'/');
    if (!end) return strlen(p)>sizeof(wallpaper)-1 && poster_ends(p,wallpaper) &&
        !strcmp(leaf,"Wallpaper.plist") ? PosterManifest : -1;
    if ((size_t)(end-p)<=sizeof(wallpaper)-1 ||
        memcmp(end-(sizeof(wallpaper)-1),wallpaper,sizeof(wallpaper)-1)) return -1;
    const char *rest=poster_after(end+1,"7565.iOS_17_Background-414w-896h@2x~iphone.ca");
    int floating=!rest;
    if (floating) rest=poster_after(end+1,"7565.iOS_17_Floating-414w-896h@2x~iphone.ca");
    if (!rest) {
        const char *anim=end+1;
        return !strcmp(leaf,"main.caml") && !strchr(anim,'/') &&
            strlen(anim)>3 && poster_ends(anim,".ca") ? PosterOtherCaml : -1;
    }
    if (!*rest && !strcmp(leaf,"main.caml")) return floating?PosterFloatingCaml:PosterBackgroundCaml;
    if (!*rest && poster_png_index(leaf,floating)>=0) return floating?PosterFloatingPng:PosterBackgroundPng;
    if (strcmp(rest,"/assets") || !(poster_ends(leaf,".HEIC") || poster_ends(leaf,".heic"))) return -1;
    return floating?PosterFloatingHeic:PosterBackgroundHeic;
}

// Only observe stock providers inside the versioned extension store.
static int poster_extension_kind(const char *parent,const char *leaf) {
    unsigned version=0;
    const char *tail=poster_store_tail(parent,&version);
    if (!tail || !version || !(tail=poster_after(tail,"/Extensions/"))) return -1;
    if (poster_after(tail,"com.apple.MercuryPoster/") &&
        poster_after(leaf,"RuntimeSnapshot-") && strlen(leaf)>25) {
        if (poster_ends(leaf,"-lock.atx")) return PosterMercuryLock;
        if (poster_ends(leaf,"-home.atx")) return PosterMercuryHome;
    }
    if (poster_after(tail,"com.apple.WallpaperKit.CollectionsPoster/") &&
        poster_ends(tail,"/wallpaper.ca") && !strcmp(leaf,"main.caml")) return PosterCollectionsCaml;
    return -1;
}

void myron_poster_io_record(const char *parent,const char *leaf,unsigned data,unsigned op,
                            unsigned error,unsigned requested,unsigned value,uintptr_t token,
                            unsigned generation,unsigned reader) {
    if (op>=PosterIOOps || !*leaf || strchr(leaf,'/')) return;
    int kind;
    unsigned version=0;
    if (data==2) {
        if (op>1) return;
        kind=poster_backing_kind(parent,leaf);
        if (kind<0) kind=poster_extension_kind(parent,leaf);
        if (kind<0) return;
    } else if (data) {
        int role=poster_role(parent,&version);
        if (op>=4 && (role<0 || role==0)) {
            // An attribute query on the version directory has the datastore as parent.
            char whole[320];
            int n=snprintf(whole,sizeof(whole),"%s/%s",parent,leaf);
            int directory=(n>0 && (size_t)n<sizeof(whole))?poster_role(whole,&version):-1;
            if (directory>=0) {
                kind=PosterStoreDir;
                if (op==6) poster_note_lookup((unsigned)directory,version,error);
                if (op==4 || op==5)
                    poster_pair_attribute((unsigned)directory,version,op,error,requested,value,token,generation);
            }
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
        if (op<=1 && ((kind>=PosterBackgroundCaml && kind<=PosterFloatingHeic) || kind>=PosterBackgroundPng)) {
            int index=poster_png_index(leaf,kind==PosterFloatingPng || kind==PosterBackingFloatingPng);
            unsigned mask=(reader&127u) | (index>=0 ? 1u<<(16+index) : 0u);
            __atomic_fetch_or(&poster_art_reads[kind],mask,__ATOMIC_RELAXED);
        }
        if (requested && kind<=PosterStoreSidecar && op>=1 && op<=3) {
            __atomic_fetch_or(&poster_open_attrs[kind][op].classes,
                              1u<<(value<31?value:31),__ATOMIC_RELAXED);
            __atomic_fetch_add(&poster_open_attrs[kind][op].active,1,__ATOMIC_RELEASE);
        }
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
                                     "background_caml","floating_caml","background_heic","floating_heic",
                                     "stock_defaults","stock_collection","stock_manifest","stock_defaults_generic",
                                     "stock_collections_phone","stock_collections_generic",
                                     "stock_wallpapers_phone","stock_wallpapers_generic",
                                     "background_png","floating_png","backing_background_caml","backing_floating_caml",
                                     "backing_background_png","backing_floating_png",
                                     "other_caml","mercury_lock","mercury_home","collections_caml"};
    _Static_assert(sizeof(kinds)/sizeof(kinds[0])==PosterIOKinds,"poster kind count");
    static const char *const ops[]={"open","compound_open","compound_create","create","set_protection","get_protection",
                                     "lookup","lookup_error","mkdir","mkdir_error"};
    static const char *const dirs[]={"version","Extensions","GalleryCache"};
    for (unsigned r=0;r<PosterRoles;++r) {
        unsigned state=__atomic_load_n(&poster_roundtrip[r].state,__ATOMIC_ACQUIRE);
        if (state<2) continue;
        char line[170];
        if (state==4) {
            snprintf(line,sizeof(line),"poster_class directory=%s version=%u set_class=4 set_errno=0 get_errno=%u returned=%u read_class=%u\n",
                     dirs[r],poster_roundtrip[r].version,poster_roundtrip[r].read_error,
                     poster_roundtrip[r].returned,poster_roundtrip[r].read_class);
        } else {
            snprintf(line,sizeof(line),"poster_class directory=%s version=%u set_class=4 set_errno=0 read_pending=1\n",
                     dirs[r],poster_roundtrip[r].version);
        }
        log_text(out,cap,at,line);
    }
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
        if (ok && k<=PosterStoreSidecar && op>=1 && op<=3) {
            unsigned active=__atomic_load_n(&poster_open_attrs[k][op].active,__ATOMIC_ACQUIRE);
            unsigned mask=__atomic_load_n(&poster_open_attrs[k][op].classes,__ATOMIC_RELAXED);
            snprintf(line,sizeof(line),"poster_open_attrs kind=%s op=%s ok_active=%u class_mask=0x%x\n",
                     kinds[k],ops[op],active,mask);
            log_text(out,cap,at,line);
        }
    }
    for (unsigned k=0;k<PosterIOKinds;++k) {
        unsigned mask=__atomic_load_n(&poster_art_reads[k],__ATOMIC_RELAXED);
        if (!mask) continue;
        char line[100];
        snprintf(line,sizeof(line),"poster_art kind=%s readers=0x%x png_mask=0x%x\n",kinds[k],mask&127u,mask>>16);
        log_text(out,cap,at,line);
    }
    for (unsigned r=0;r<PosterRoles;++r) {
        unsigned ok=__atomic_load_n(&poster_lookup[r].ok,__ATOMIC_ACQUIRE);
        unsigned misses=__atomic_load_n(&poster_lookup[r].enoent,__ATOMIC_RELAXED);
        if (!ok && !misses) continue;
        char line[128];
        snprintf(line,sizeof(line),"poster_lookup directory=%s ok=%u enoent=%u ok_min=%u ok_max=%u\n",
                 dirs[r],ok,misses,ok?__atomic_load_n(&poster_lookup[r].low,__ATOMIC_RELAXED):0,
                 ok?__atomic_load_n(&poster_lookup[r].high,__ATOMIC_RELAXED):0);
        log_text(out,cap,at,line);
    }
}
