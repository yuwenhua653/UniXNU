"""Host checks for myron's 7565 mount and its private Data write boundaries."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'myron-runtime'))
import wallpaper_catalog
import wallpaper_overlay as wp


class WallpaperOverlay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root/'myron-wallpaper.json'
        collection = self.root/wp.ROOT/'iOS_17~iphone.wallpaperCollection'
        self.folder = collection/'Wallpapers'/f'7565.iOS_17-{wp.SCREEN}.wallpaper'
        self.folder.mkdir(parents=True)
        self.names = {k: f'7565.iOS_17_{n}-{wp.SCREEN}.ca' for k,n,_ in wp.LAYERS}
        self.docs = []
        for (key, kind, count) in wp.LAYERS:
            d = self.folder/self.names[key]
            (d/'assets').mkdir(parents=True)
            items = (['Background Light', 'Background Dark'] if kind == 'Background' else
                     [f'Shape {i}' for i in range(count)])
            refs = []
            for i,item in enumerate(items):
                path = f'assets/{item}.HEIC'
                (d/path).write_bytes(b'private-original-image')
                refs.append(f'<img src="{"/" if i%2 else ""}{quote(path)}"/>')
            main = d/'main.caml'
            main.write_bytes(('<caml name="PRIVATE-DOCUMENT">\r\n' + ''.join(refs) + refs[0] + '</caml>').encode())
            self.docs.append(main)
        for path, item in [
                (collection.parent.parent/'DefaultWallpapers~iphone.plist', {
                    'default':dict(collectionIdentifier='common',wallpaperIdentifier=7565)}),
                (collection/'WallpaperCollection.plist', dict(identifier='common', order=[7565])),
                (self.folder/'Wallpaper.plist', dict(identifier=7565,logicalScreenClass=wp.SCREEN,
                    assets={'lockAndHome':{'default':self.names}}))]:
            path.write_bytes(plistlib.dumps(item))
        def checked(directory, names):
            return {n:dict(width=100, height=200, color_type=6) for n in names}
        with patch('wallpaper_catalog.decode_layer', checked):
            self.report = wallpaper_catalog.verify_default_wallpaper(self.root,'iPhone11,8', decode_images=True)

    def plan_files(self):
        return wp.plan_overlay(self.root, self.report, self.plan)

    def test_art_budget_before_prelink(self):
        light, dark, clear = wp.images()
        self.assertLessEqual(len(light) + len(dark) + len(clear), 64*1024)
        with patch.object(wp, 'BUDGET', len(light) + len(dark) + len(clear) - 1):
            with self.assertRaisesRegex(ValueError, 'over budget'):
                wp.images()

    def test_scope_and_no_donor_copy(self):
        inputs = {f:f.read_bytes() for f in self.folder.rglob('*') if f.is_file()}
        summary = self.plan_files()
        self.assertEqual(summary['variants'],[2,11])
        self.assertEqual(inputs,{f:f.read_bytes() for f in self.folder.rglob('*') if f.is_file()})
        plan = self.plan.read_text()
        for token in ('PRIVATE-DOCUMENT','private-original-image','Background%20Dark','.HEIC'):
            self.assertNotIn(token,plan)
        self.assertEqual([row['dark'] for row in json.loads(plan)], [0,0])
        with self.assertRaises(FileExistsError):
            self.plan_files()

    def test_xml_entities_percent_urls_and_unlabeled_pair(self):
        path=self.docs[0]
        data=path.read_bytes()
        for old,new,encoded in [('Background Light','A & B','A%20&amp;%20B'),
                                ('Background Dark','C D','C&#32;D')]:
            (path.parent/'assets'/f'{old}.HEIC').rename(path.parent/'assets'/f'{new}.HEIC')
            data=data.replace(quote(old).encode(),encoded.encode())
        path.write_bytes(data.replace(b'/assets/',b'%2Fassets%2F'))
        report=wallpaper_catalog.inspect_layer(path.parent)
        report['decoded_images']={p: {} for p in report['references']['main.caml']['local']}
        self.report['layers'][wp.LAYERS[0][0]]=report
        self.plan_files()
        layer=json.loads(self.plan.read_bytes())[0]
        self.assertEqual(layer['dark'],1)
        self.assertEqual([e[-1] for e in layer['edits']],[0,1,0])

    def test_reject_other_target_and_unmapped_image(self):
        self.report['wallpaper_id']=7570
        with self.assertRaisesRegex(ValueError,'wrong phone'):
            self.plan_files()
        self.report['wallpaper_id']=7565
        path = self.docs[0]
        path.write_bytes(path.read_bytes().replace(b'Dark.HEIC',b'Secret.HEIC'))
        with self.assertRaisesRegex(ValueError,'unknown HEIC'):
            self.plan_files()
        self.assertFalse(self.plan.exists())

    def test_structural_rewrite_preserves_metadata_and_byte_offsets(self):
        # Each marker is a synthetic input. The expected result is independent
        # of the XML scanner, including line endings, quotes and CDATA markers.
        template = (
            '<?xml version="1.0" encoding="UTF-8"?>\r\n'
            '<caml name="雪.HEIC-preview" empty="">\r\n'
            '<!-- src="assets/ignore.HEIC" --><?note file="unused.heic"?>'
            '<a key="x > y" src=\'@0@\'/><b><![CDATA[@1@]]></b>'
            '<c src="" name=\'x"y\' url="@2@"/><d>@3@</d></caml>'
        ).encode()
        raw = expected = template
        values = (b'assets/Background%20Light.HEIC', b'/assets/Background Dark.HEIC',
                  b'assets%2FBackground&#x20;Light%2eHEIC', b'assets/Background&#32;Dark.HEIC')
        replacements = (b'myron-01.png', b'/myron-00.png', b'myron-01.png', b'myron-00.png')
        for j, (old, new) in enumerate(zip(values, replacements)):
            marker = f'@{j}@'.encode()
            raw = raw.replace(marker, old)
            expected = expected.replace(marker, new)
        self.docs[0].write_bytes(raw)
        self.plan_files()
        layer = json.loads(self.plan.read_bytes())[0]
        self.assertEqual(layer['before'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(layer['after'], hashlib.sha256(expected).hexdigest())
        result = bytearray(raw)
        for start, size, image, slash in reversed(layer['edits']):
            result[start:start+size] = ('/'*slash + wp.filename(image)).encode()
        self.assertEqual(result, expected)

    def test_unknown_cdata_and_split_reference_fail_closed(self):
        raw = self.docs[0].read_bytes()
        for ref in (b'<![CDATA[assets/unknown.HEIC]]>', b'assets/unknown.HE<!--gap-->IC',
                    b'assets/unknown%2Eheic?scale=2', b'assets/unknown.HEIC#frame'):
            with self.subTest(ref=ref):
                self.docs[0].write_bytes(raw.replace(b'</caml>', b'<a>'+ref+b'</a></caml>'))
                with self.assertRaisesRegex(ValueError, 'HEIC reference'):
                    self.plan_files()
                self.assertFalse(self.plan.exists())

    def test_private_preflight_exports_only_totals(self):
        path = Path(__file__).resolve().parents[1]/'myron27-library-index.py'
        spec = importlib.util.spec_from_file_location('index', path)
        index = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(index)
        result = index.check_wallpaper_overlay(self.root, self.report, self.root)
        self.assertEqual(result, dict(image_slots=[2,11], edits=[3,12],
                                     png_bytes=sum(map(len, wp.images()))))
        self.assertTrue(self.plan.is_file())

    def test_edit_capacity_and_coverage_are_separate_errors(self):
        raw = self.docs[0].read_bytes()
        extra = b'<i src="assets/Background%20Light.HEIC"/>'
        for doc, err in ((raw.replace(b'</caml>', extra*wp.LIMIT + b'</caml>'), 'edit limit'),
                         (raw.replace(b'Dark.HEIC', b'Light.HEIC'), 'incomplete image coverage')):
            with self.subTest(err=err):
                self.docs[0].write_bytes(doc)
                with self.assertRaisesRegex(ValueError, err):
                    self.plan_files()
                self.assertFalse(self.plan.exists())

    def test_reject_bad_offsets_before_render(self):
        self.plan_files()
        plan = json.loads(self.plan.read_bytes())
        plan[1]['edits'][0][1] = plan[1]['length']+2
        self.plan.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError,'invalid edit'):
            wp.constants(self.plan)

    def test_edit_table_capacity_and_field_width(self):
        raw = self.docs[0].read_bytes()
        extra = b'<i src="assets/Background%20Light.HEIC"/>'
        path = self.docs[0]
        path.write_bytes(raw.replace(b'</caml>', extra*254 + b'</caml>'))
        with self.assertRaisesRegex(ValueError, 'edit limit'):
            self.plan_files()
        path.write_bytes(raw.replace(b'</caml>', extra*253 + b'</caml>'))
        self.plan_files()
        layers = json.loads(self.plan.read_bytes())
        self.assertEqual(len(layers[0]['edits']), 256)
        # An otherwise in-bounds edit must not silently truncate in the C table.
        layer = layers[1]
        layer['edits'][-1][1] = 65536
        layer['length'] = layer['edits'][-1][0] + 65536
        self.plan.write_text(json.dumps(layers))
        with self.assertRaisesRegex(ValueError, 'invalid edit'):
            wp.constants(self.plan)

    def test_real_c_installer_and_linked_art(self):
        # Match the observed reference count with synthetic data; repeated
        # image uses must each be rewritten by the compiled installer.
        floating = self.docs[1]
        extra = b'<i src="assets/Shape%200.HEIC"/>'
        floating.write_bytes(floating.read_bytes().replace(b'</caml>', extra*240 + b'</caml>'))
        self.plan_files()
        self.assertEqual(len(json.loads(self.plan.read_bytes())[1]['edits']), 252)
        template=Path(wallpaper_catalog.__file__).with_name('MyronGpuAddonPrepare.h').read_text()
        generated=wp.integrate(template, self.plan)
        self.assertIn('[myron wallpaper] err=%d B=%d/%d F=%d/%d', generated)
        self.assertIn('native_gpu_addon_stage==5 && !native_gpu_addon_status',generated)
        for token in ('PRIVATE-DOCUMENT','private-original-image','Background%20Dark','.HEIC'):
            self.assertNotIn(token,generated)
        start=generated.index('struct myron_wp_edit {')
        end=generated.index('static void\nnative_gpu_addon_prepare(', start)
        docs=','.join(json.dumps(p.read_bytes().decode('ascii')) for p in self.docs)
        source=self.root/'host.c'
        source.write_text(HEADER.replace('/*DOCS*/',docs)+generated[start:end]+TEST)
        binary=self.root/'host'
        flags=[] if sys.platform=='darwin' else ['-lcrypto']
        subprocess.run([os.environ.get('CC','cc'),'-O2','-std=c11','-Wall','-Wextra','-Werror',
                        '-Wno-unused-parameter',str(source),'-o',str(binary),*flags],check=True)
        subprocess.run([str(binary)],check=True)
        self.assertTrue(wp.verify_linked(binary,self.plan)['linked'])
        with self.assertRaisesRegex(ValueError,'missing overlay'):
            wp.verify_linked(source,self.plan)


HEADER = r'''
#include <stdint.h>
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#ifdef __APPLE__
#define COMMON_DIGEST_FOR_OPENSSL
#include <CommonCrypto/CommonDigest.h>
#else
#define OPENSSL_SUPPRESS_DEPRECATED
#include <openssl/sha.h>
#endif
/* Use independent host peers even with strict C11 Darwin SDK headers. */
#undef user_addr_t
#undef caddr_t
#define user_addr_t uint64_t
#define caddr_t char *
typedef void *proc_t;
typedef void *vfs_context_t;
typedef const char *vnode_t;
#define NULLVP NULL
#define VREG 1
#define O_NOFOLLOW 8
#define FREAD 1
#define MNT_RDONLY 1
#define UIO_READ 1
#define UIO_SYSSPACE 1
#define IO_NOAUTH 0
#define Z_WAITOK 0
#define vfs_context_current() NULL
#define vfs_context_proc(x) NULL
#define vfs_context_ucred(x) NULL
#define vnode_vtype(x) 1
#define vnode_mount(x) x
#define vfs_flags(x) (fault==4 ? 0:1)
#define VATTR_INIT(x) ((void)0)
#define VATTR_WANTED(x,y) ((void)0)
struct vnode_attr { size_t va_data_size; };
static const char *docs[]={/*DOCS*/};
static int fault,handles,allocs,writes,mounts,checks;
static int PE_parse_boot_argn(const char *arg,uint32_t *value,size_t n){
    assert(!strcmp(arg,"myron-wp-stock"));*value=fault==1;return *value;
}
static uint8_t *kalloc_data(size_t len,int flags){
    if(fault==2 && allocs)return NULL;
    allocs++;return malloc(len);
}
static void kfree_data(void *data,size_t size){allocs--;free(data);}
static int vnode_open(const char *path,int flags,int mode,int misc,vnode_t *out,vfs_context_t ctx){
    assert(!strncmp(path,"/Library/Wallpaper/",19) && strstr(path,"/main.caml"));
    assert(flags==(FREAD|O_NOFOLLOW));
    int f=strstr(path,"Floating")!=NULL;
    if(f && fault==3)return ENOENT;
    *out=docs[f];handles++;return 0;
}
static int vnode_getattr(vnode_t vp,struct vnode_attr *va,vfs_context_t ctx){
    va->va_data_size=strlen(vp)+(fault==5);return 0;
}
static int vnode_close(vnode_t vp,int flags,vfs_context_t ctx){handles--;return 0;}
static int vn_rdwr(int op,vnode_t vp,caddr_t buf,int n,int off,int sys,int flags,void *cred,int *resid,proc_t p){
    assert((size_t)n==strlen(vp));memcpy(buf,vp,n);
    if(vp==docs[1] && fault==6)buf[0]^=1;
    if(fault==7)*resid=1;
    return 0;
}
static int native_gpu_addon_parents(proc_t p,user_addr_t scratch,const char *path){
    assert(strstr(path,"/private/var/ngpu/myron-wallpaper-")==path);
    return fault==8?EINVAL:0;
}
static int native_gpu_addon_write(proc_t p,user_addr_t scratch,const char *path,const uint8_t *data,
                                  uint64_t n,uint32_t mode,vfs_context_t ctx){
    assert(mode==0644 && !mounts);writes++;
    if(fault==9 && writes==15)return ENOSPC;
    if(strstr(path,"main.caml")){
        char *markup=malloc(n+1);memcpy(markup,data,n);markup[n]='\0';
        assert(!strstr(markup,"HEIC") && strstr(markup,"PRIVATE-DOCUMENT"));
        assert(strstr(markup,"/myron-") && strstr(markup,"=\"myron-"));
        assert(strstr(markup,strstr(path,"/F/")?"myron-10.png":"myron-01.png"));
        free(markup);
    }else{
        assert(n>60 && !memcmp(data,"\x89PNG\r\n\x1a\n",8));
        assert(data[25]==(strstr(path,"/F/")?6:2));checks++;
    }
    return fault==10?-1:0;
}
static void native_gpu_addon_mount(proc_t p,user_addr_t scratch,user_addr_t offset,const char *src,
        size_t ns,const char *point,size_t np,const char *lower,const char *own,
        volatile int *stage,volatile int *status){
    assert(writes==15 && checks==13 && offset==0x800 && np>140 && np<=224 && ns<96);
    assert(np==strlen(point)+1 && ns==strlen(src)+1);
    assert(offset+0x20+np<=offset+0x100 && offset+0x100+ns<0xa00);
    assert(strstr(point,mounts?"Floating":"Background") && strstr(src,mounts?"/F":"/B"));
    assert(strstr(lower,"/assets") && strstr(own,"/myron-00.png"));
    mounts++;
    *stage=5;*status=0;
    if(fault==11 && mounts==1){*stage=2;*status=EIO;}
    if(fault==12 && mounts==2){*stage=4;*status=ENOENT;}
}
'''

TEST = r'''
int main(void){
    puts("[myron wallpaper]");
    for(fault=0;fault<=12;fault++){
        writes=mounts=checks=0;
        myron_wp_prepare(NULL,0);
        assert(!handles && !allocs);
        if(!fault || fault==10){
            assert(!myron_wp_error && mounts==2 && writes==15 && checks==13);
        }else{
            assert(myron_wp_error);
            if(fault<=8)assert(!writes);
            if(fault<11)assert(!mounts);
            if(fault==11)assert(mounts==1);
            if(fault==12)assert(mounts==2 && myron_wp_status[1]==ENOENT);
        }
    }
    return 0;
}
'''

if __name__ == '__main__':
    unittest.main()
