/* Myron 24A446 only. Recreate two CAMLs in a private Data directory from
 * checked, read-only originals. Keep the sealed assets and metadata below
 * the union. No catalog, poster database, cache or GPU addon is changed. */
struct myron_wp_edit {
    uint32_t start;
    uint16_t length;
    uint8_t image, slash;
};
struct myron_wp_layer {
    char point[224], source[96];
    uint8_t before[32], after[32];
    uint32_t length, dark, count;
    struct myron_wp_edit edits[256];
};
/* 24A446 uses 252 references in one layer. Keep the old 2 KiB budget. */
_Static_assert(sizeof(((struct myron_wp_layer *)0)->edits) == 2048, "wallpaper edit budget");
/* MYRON_WALLPAPER_CONSTANTS */

static volatile int myron_wp_stage[2], myron_wp_status[2];
static volatile int myron_wp_error = ECANCELED;

static int
myron_wp_check(const uint8_t *bytes, uint32_t size, const uint8_t *expected)
{
    SHA256_CTX hash;
    uint8_t digest[32];
    SHA256_Init(&hash);
    SHA256_Update(&hash, bytes, size);
    SHA256_Final(digest, &hash);
    return memcmp(digest, expected, sizeof digest) ? EINVAL : 0;
}

static int
myron_wp_read(const struct myron_wp_layer *layer, uint8_t *bytes, uint32_t *output)
{
    vfs_context_t ctx=vfs_context_current();
    vnode_t vp=NULLVP;
    char path[256];
    if (snprintf(path,sizeof path,"%s/main.caml",layer->point)>=(int)sizeof path) return ENAMETOOLONG;
    int error=vnode_open(path,FREAD|O_NOFOLLOW,0,0,&vp,ctx);
    if (error) return error;
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_WANTED(&va,va_data_size);
    if (vnode_vtype(vp)!=VREG || !(vfs_flags(vnode_mount(vp))&MNT_RDONLY) ||
        vnode_getattr(vp,&va,ctx) || va.va_data_size!=layer->length) error=EINVAL;
    int resid=0;
    if (!error) error=vn_rdwr(UIO_READ,vp,(caddr_t)bytes,(int)layer->length,0,UIO_SYSSPACE,IO_NOAUTH,
        vfs_context_ucred(ctx),&resid,vfs_context_proc(ctx));
    int closed=vnode_close(vp,FREAD,ctx);
    if (!error) error=closed;
    if (!error && resid) error=EIO;
    if (!error) error=myron_wp_check(bytes,layer->length,layer->before);
    if (error) return error;
    if (layer->count > sizeof layer->edits / sizeof layer->edits[0]) return EINVAL;
    uint32_t from=0, to=0;
    for (uint32_t i=0;i<layer->count;i++) {
        const struct myron_wp_edit *e=&layer->edits[i];
        char name[16];
        int n=snprintf(name,sizeof name,"%smyron-%02u.png",e->slash?"/":"",(unsigned)e->image);
        if (n!=(e->slash?13:12) || e->start<from || e->start>layer->length ||
            e->length>layer->length-e->start || e->length<(uint32_t)n) return EINVAL;
        memmove(bytes+to,bytes+from,e->start-from);
        to+=e->start-from;
        memcpy(bytes+to,name,(size_t)n);
        to+=(uint32_t)n;
        from=e->start+e->length;
    }
    memmove(bytes+to,bytes+from,layer->length-from);
    *output=to+(layer->length-from);
    return myron_wp_check(bytes,*output,layer->after);
}

static int
myron_wp_store(proc_t p, user_addr_t scratch, const char *path, const uint8_t *data, size_t size)
{
    int error=native_gpu_addon_parents(p,scratch,path);
    if (error) return error;
    error=native_gpu_addon_write(p,scratch,path,data,size,0644,vfs_context_current());
    return error==-1 ? 0 : error;
}

static int
myron_wp_stage_files(proc_t p, user_addr_t scratch, const struct myron_wp_layer *layer,
    const uint8_t *caml, uint32_t length, unsigned count)
{
    char path[160];
    for (unsigned i=0;i<count;i++) {
        if (snprintf(path,sizeof path,"%s/myron-%02u.png",layer->source,i)>=(int)sizeof path) return ENAMETOOLONG;
        const uint8_t *png=myron_wp_clear;
        size_t size=sizeof myron_wp_clear;
        if (count==2) {
            png=i==layer->dark ? myron_wp_dark : myron_wp_light;
            size=i==layer->dark ? sizeof myron_wp_dark : sizeof myron_wp_light;
        }
        int error=myron_wp_store(p,scratch,path,png,size);
        if (error) return error;
    }
    if (snprintf(path,sizeof path,"%s/main.caml",layer->source)>=(int)sizeof path) return ENAMETOOLONG;
    return myron_wp_store(p,scratch,path,caml,length);
}

static int
myron_wp_run(proc_t p, user_addr_t scratch)
{
    uint32_t stock=0;
    if (PE_parse_boot_argn("myron-wp-stock",&stock,sizeof stock) && stock) return ECANCELED;
    uint8_t *doc[2]={NULL,NULL};
    uint32_t sizes[2]={0,0};
    int error=0;
    /* Validate both originals before writing either layer. Do not mount
     * anything until every new file was synced and checked or reused. */
    for (unsigned i=0;i<2 && !error;i++) {
        const struct myron_wp_layer *l=&myron_wp_layers[i];
        doc[i]=kalloc_data(l->length,Z_WAITOK);
        error=doc[i] ? myron_wp_read(l,doc[i],&sizes[i]) : ENOMEM;
    }
    for (unsigned i=0;i<2 && !error;i++)
        error=myron_wp_stage_files(p,scratch,&myron_wp_layers[i],doc[i],sizes[i],i ? 11 : 2);
    for (unsigned i=0;i<2;i++) {
        if (doc[i]) kfree_data(doc[i],myron_wp_layers[i].length);
    }
    if (error) return error;
    for (unsigned i=0;i<2;i++) {
        const struct myron_wp_layer *l=&myron_wp_layers[i];
        char lower[256], own[256];
        if (snprintf(lower,sizeof lower,"%s/assets",l->point)>=(int)sizeof lower ||
            snprintf(own,sizeof own,"%s/myron-00.png",l->point)>=(int)sizeof own) return ENAMETOOLONG;
        native_gpu_addon_mount(p,scratch,0x800,l->source,strlen(l->source)+1,l->point,strlen(l->point)+1,
            lower,own,&myron_wp_stage[i],&myron_wp_status[i]);
        if (myron_wp_status[i]) return myron_wp_status[i];
        if (myron_wp_stage[i]!=5) return EIO;
    }
    return 0;
}

static void
myron_wp_prepare(proc_t p, user_addr_t scratch)
{
    myron_wp_error=myron_wp_run(p,scratch);
}
