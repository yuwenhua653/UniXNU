#!/usr/bin/env python3
"""Exercise seed identity and app budgeting before a native build."""
import argparse
import ast
import contextlib
import hashlib
import io
import json
import re
import plistlib
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch
p=argparse.ArgumentParser();p.add_argument('--device',type=Path,required=True);p.add_argument('--seed',type=Path)
a,rest=p.parse_known_args();sys.path.insert(0,str(a.device.resolve()))
sys.path.insert(1,str(Path(__file__).resolve().parents[1]/'myron-runtime'))
import find_data_seed_source as sources
import staged_apps as apps
import reuse_data_seed as seed
import prepare_data_volume as volume

class Upgrade(unittest.TestCase):
    def test_seed_carrier_skips_expired_forks_and_unsuccessful_runs(self):
        repo, branch = 'owner/project', 'test'
        ref = dict(repository_id=3, head_repository_id=3, head_branch=branch, head_sha='a'*40)
        def artifact(number, *, expired=False, **changes):
            return dict(id=number+100, name=sources.ARTIFACT, expired=expired,
                        workflow_run=dict(ref, id=number, **changes))
        run = dict(status='completed', conclusion='success', event='push', path=sources.WORKFLOW,
                   head_branch=branch, head_sha=ref['head_sha'], head_repository=dict(full_name=repo))
        pages = [{'artifacts': [artifact(i, expired=True) for i in range(100)]},
                 {'artifacts': [artifact(5,head_repository_id=4), artifact(4,head_branch='other'),
                                artifact(3),artifact(2),artifact(1)]},
                 dict(run,conclusion='failure'),dict(run,path='.github/workflows/other.yml'),run]
        with patch.object(sources,'api',side_effect=pages) as query:
            self.assertEqual(sources.select_source(repo,branch),
                             dict(run_id=1,artifact_id=101,commit=ref['head_sha']))
        endpoint = f'repos/{repo}/actions'
        self.assertEqual([call.args[0] for call in query.call_args_list],
                         [f'{endpoint}/artifacts?name={sources.ARTIFACT}&per_page=100&page={n}' for n in (1,2)]
                         + [f'{endpoint}/runs/{n}' for n in (3,2,1)])
        with patch.object(sources,'api',return_value={'artifacts': []}):
            with self.assertRaisesRegex(ValueError,'No retained'):
                sources.select_source(repo,branch)

    def test_seed_only_fallback_requires_same_successful_producer(self):
        repo, branch = 'owner/project', 'test'
        ref = dict(repository_id=3, head_repository_id=3, head_branch=branch, head_sha='b'*40)
        def artifact(number, **changes):
            return dict(id=100+number, name=sources.SEED_ARTIFACT, expired=False,
                        workflow_run=dict(ref, id=number, **changes))
        run = dict(status='completed', conclusion='success', event='push', path=sources.WORKFLOW,
                   head_branch=branch, head_sha=ref['head_sha'], head_repository=dict(full_name=repo))
        pages = [
            {'artifacts': [dict(artifact(9), name=sources.ARTIFACT, expired=True)]},
            {'artifacts': [dict(artifact(8), expired=True), artifact(7, head_repository_id=4),
                           artifact(6, head_branch='other'), artifact(5), artifact(4), artifact(3),
                           artifact(2), artifact(1)]},
            dict(run, conclusion='failure'), dict(run, path='.github/workflows/other.yml'),
            dict(run, head_sha='a'*40), dict(run, head_repository=dict(full_name='fork/project')), run,
        ]
        with patch.object(sources, 'api', side_effect=pages) as query:
            self.assertEqual(sources.select_source(repo, branch),
                             dict(run_id=1, artifact_id=101, commit=ref['head_sha'],
                                  seed_file='retained-data.dbr'))
        self.assertIn(f'name={sources.SEED_ARTIFACT}&', query.call_args_list[1].args[0])

    def test_seed_only_cli_checks_contents_and_excludes_native_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, output = root/'retained-data.dbr', root/'out'
            source.write_bytes(b'packed seed fixture')
            args = ['--seed-file', str(source), '--out', str(output)]
            producer = ['--run-id', '42', '--source-commit', 'a'*40]
            for extra in (['--boot', 'boot'], ['--manifest', 'deployment.json']):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    seed.main(args + producer + extra)
            for incomplete in ([], producer[:2], producer[2:], ['--run-id', '42', '--source-commit', 'bad']):
                with self.assertRaisesRegex(ValueError, 'run and commit'):
                    seed.main(args + incomplete)
            with self.assertRaisesRegex(ValueError, 'seed differs'):
                seed.main(args + producer)
            self.assertFalse(output.exists())
            with patch.object(seed, 'TRANSPORT', hashlib.sha256(source.read_bytes()).hexdigest()):
                with contextlib.redirect_stdout(io.StringIO()):
                    seed.main(args + producer)
                self.assertEqual(output.read_bytes(), source.read_bytes())
                source.write_bytes(b'corrupt fixture')
                with self.assertRaisesRegex(ValueError, 'seed differs'):
                    seed.main(args + producer)
                self.assertEqual(output.read_bytes(), b'packed seed fixture')

    def test_seed_carrier_requires_matching_producer_and_boot(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            boot, manifest, output = root/'root-startup.img', root/'deployment.json', root/'seed'
            boot.write_bytes(b'ANDROID!'+bytes(512))
            manifest.write_text(json.dumps({'image_reports': {boot.name: {}}}))
            producer = dict(run_id='42', source_commit='a'*40,
                            boot_sha256='0'*64, manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest())
            def check(message):
                (root/'producer.json').write_text(json.dumps(producer))
                with self.assertRaisesRegex(ValueError,message):
                    seed.extract(boot,manifest,output,run_id=42,source_commit='a'*40)
                self.assertFalse(output.exists())
            check('boot image identity')
            producer['manifest_sha256'] = '0'*64
            check('manifest digest')
            producer['source_commit'] = 'b'*40
            check('selected run and commit')
            with self.assertRaisesRegex(ValueError,'Wrong retained-seed boot'):
                seed.extract(boot,manifest,output)

    def test_app_capacity_refreshes_stale_mount_cache_before_copy(self):
        upstream=(Path(__file__).parent/'fixtures/myron-staged-apps-upstream.c').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);plan=root/'plan.json'
            plan.write_text(json.dumps(dict(build='24A446',selected=['MobileNotes.app'],allocation_bytes=20<<20)))
            code=apps.source(upstream,plan)
            start=code.index('static uint64_t myron_apps_cached_mib')
            helpers=code[start:code.index('/* 0 not reached',start)]
            start=code.index('\t/* Refresh the mounted filesystem')
            guard=code[start:code.index('\tconst uint32_t chunk =',start)]
            shim=r'''
#include <stdint.h>
#include <stddef.h>
#include <errno.h>
#include <assert.h>
struct vfsstatfs { int32_t f_bsize; uint64_t f_bavail; };
static struct vfsstatfs cache,fresh;
static int updates,put_calls,entered,refresh_error,native_staged_apps_stage,last_error;
#define VFS_KERNEL_EVENT 1
static const struct vfsstatfs *vfs_statfs(void *m){assert(!m);return &cache;}
static int vfs_update_vfsstat(void *m,void *ctx,int event){
 assert(!m&&!ctx&&event==VFS_KERNEL_EVENT);updates++;
 if(refresh_error)return refresh_error;
 cache=fresh;return 0;
}
static void vnode_put(void *vp){assert(!vp);put_calls++;}
static void native_staged_apps_fail(int e){last_error=e;}
HELPERS
static void prepare(void){void *data_mount=NULL,*ctx=NULL,*vp=NULL;
GUARD
 entered++;
}
static void reset(void){cache=(struct vfsstatfs){4096,0};fresh=(struct vfsstatfs){4096,262144};
 updates=put_calls=entered=refresh_error=native_staged_apps_stage=last_error=0;
 myron_apps_cached_mib=myron_apps_available_mib=myron_apps_required_mib=0;myron_apps_stat_error=0;}
int main(void){
 reset();prepare();assert(updates==1&&entered==1&&!put_calls&&!last_error);
 assert(myron_apps_cached_mib==0&&myron_apps_available_mib==1024&&myron_apps_required_mib==404);
 reset();cache.f_bavail=262144;fresh.f_bavail=1;prepare();
 assert(updates==1&&!entered&&put_calls==1&&last_error==ENOSPC&&native_staged_apps_stage==-3);
 reset();refresh_error=EIO;prepare();assert(!entered&&put_calls==1&&last_error==EIO&&native_staged_apps_stage==-4);
 reset();fresh.f_bavail=(404u<<20)/4096;prepare();assert(entered&&!last_error);
 reset();fresh.f_bavail=(404u<<20)/4096-1;prepare();assert(!entered&&last_error==ENOSPC);
 reset();fresh.f_bsize=0;prepare();assert(!entered&&last_error==ENOSPC);
 reset();fresh.f_bavail=0;prepare();assert(!entered&&last_error==ENOSPC);
 return 0;
}
'''.replace('HELPERS',helpers).replace('GUARD',guard)
            src=root/'space.c';src.write_text(shim);exe=root/'space'
            subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror',str(src),'-o',str(exe)],check=True)
            subprocess.run([str(exe)],check=True)

    def test_actual_migration_preserves_user_preferences_and_propagates_errors(self):
        fixture=Path(__file__).parent/'fixtures'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);plan=root/'plan.json'
            plan.write_text(json.dumps(dict(build='24A446',selected=['Calculator.app'],allocation_bytes=6<<20)))
            code=apps.source((fixture/'myron-staged-apps-upstream.c').read_text(),plan)
            start=code.index('static int\nmyron_apps_request_migration(')
            end=code.index('static void\nnative_staged_apps_prepare(',start)
            function=re.sub(r'\b(proc_t|user_addr_t|vfs_context_t|vnode_t|unlink_args|unlink)\b',
                            r'test_\1',code[start:end]).replace('(caddr_t)','(char *)')
            expected=plistlib.dumps(volume.desktop_preferences()['com.apple.migration'],fmt=plistlib.FMT_BINARY)
            source=(fixture/'myron-app-migration-host.c').read_text().replace('/* GENERATED_FUNCTION */',
                'static volatile int myron_apps_migration_result;\n'+function)
            source=source.replace('EXPECTED_BYTES',','.join(map(str,expected)))
            # Execute the production already-copied branch as well: its marker
            # must not suppress repair of our exact synthetic migration record.
            start=code.index('\tif (!vnode_lookup(native_staged_apps_marker,')
            end=code.index('\tint error = covered ?',start)
            cached=code[start:end]
            wrapper='''
static int native_staged_apps_stage, native_staged_apps_failed;
static const char native_staged_apps_marker[]="/marker";
static void native_staged_apps_fail(int error){native_staged_apps_failed=error;}
static void cached_prepare(test_proc_t p,test_user_addr_t scratch) {
    test_vfs_context_t ctx=0;test_vnode_t vp=NULLVP;
'''+cached+'}\n'
            source=source.replace('int main(void){',wrapper+'int main(void){')
            source=source.replace('    assert(!strcmp(path,"/private/var/mobile/Library/Preferences/com.apple.migration.plist"));',
                '    if(!strcmp(path,"/marker")){*vp=record;return 0;}\n'
                '    assert(!strcmp(path,"/private/var/mobile/Library/Preferences/com.apple.migration.plist"));',1)
            source=source.replace('    return 0;\n}', '''
    unlink_error=0;unlinks=0;
    cached_prepare(0,(uintptr_t)scratch);
    assert(native_staged_apps_stage==3 && unlinks==1 && !native_staged_apps_failed && myron_apps_migration_result==2);
    unlinks=0;record[0]^=1;
    cached_prepare(0,(uintptr_t)scratch);
    assert(!unlinks && !native_staged_apps_failed && myron_apps_migration_result==3);
    record[0]^=1;read_error=EIO;
    cached_prepare(0,(uintptr_t)scratch);
    assert(!unlinks && native_staged_apps_failed==EIO && myron_apps_migration_result==-EIO);
    return 0;
}''')
            (root/'test.c').write_text(source)
            subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror',str(root/'test.c'),'-o',str(root/'test')],check=True)
            subprocess.run([str(root/'test')],check=True)

    def test_payload_argument_reaches_actual_app_copy_guard(self):
        # Use the generated payload argument and the generated production guard,
        # rather than separately reimplementing an enable flag in this test.
        tree=ast.parse((a.device/'boot_assets.py').read_text())
        values={n.value for n in ast.walk(tree) if isinstance(n,ast.Constant) and isinstance(n.value,str)}
        arg,=[v for v in values if v.startswith('staged-apps=')]
        upstream=(Path(__file__).parent/'fixtures/myron-staged-apps-upstream.c').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);plan=root/'plan.json'
            plan.write_text(json.dumps(dict(build='24A446',selected=['Calculator.app'],allocation_bytes=6<<20)))
            code=apps.source(upstream,plan)
            start=code.index('static void\nnative_staged_apps_prepare(')
            end=code.index('\tvfs_context_t ctx =',start)
            guard=code[start:end]+'    (void)p;(void)scratch;(void)data_mount;++entered;\n}\n'
            # Darwin already defines user_addr_t (with a different C spelling).
            # Namespace only fixture types; exercise the production guard unchanged.
            guard=re.sub(r'\b(proc_t|user_addr_t|mount_t)\b',r'test_\1',guard)
            shim='''#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#include <assert.h>
typedef void *test_proc_t; typedef uintptr_t test_user_addr_t; typedef void *test_mount_t;
static unsigned entered;static const char *bootarg;
static int PE_parse_boot_argn(const char *name,void *out,int size){
 size_t n=strlen(name);if(size!=4 || strncmp(bootarg,name,n) || bootarg[n]!='=')return 0;
 *(uint32_t*)out=(uint32_t)atoi(bootarg+n+1);return 1;
}
'''+guard+'''int main(int argc,char **argv){
 assert(argc==3);bootarg=argv[1];native_staged_apps_prepare(0,0,0);
 assert(entered==(unsigned)atoi(argv[2]));return 0;
}
'''
            src=root/'guard.c';src.write_text(shim);exe=root/'guard'
            subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror',str(src),'-o',str(exe)],check=True)
            for value,expected in [(arg,'1'),('','0'),('staged-apps=0','0'),('staged-apps=2','0'),('sheng-staged-apps=1','0')]:
                subprocess.run([str(exe),value,expected],check=True)
            empty=apps.source(upstream,root/'absent-plan.json')
            start=empty.index('static void\nnative_staged_apps_prepare(')
            end=empty.index('\tvfs_context_t ctx =',start)
            empty_guard=empty[start:end]+'    (void)p;(void)scratch;(void)data_mount;++entered;\n}\n'
            empty_guard=re.sub(r'\b(proc_t|user_addr_t|mount_t)\b',r'test_\1',empty_guard)
            src.write_text(shim.replace(guard,empty_guard))
            subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror',str(src),'-o',str(exe)],check=True)
            subprocess.run([str(exe),arg,'0'],check=True)

    def test_budget_skips_oversized_tree_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'apps';src.mkdir()
            for name in ('MobileNotes.app','Big.app','Small.app','Linked.app'):
                (src/name).mkdir();(src/name/'signed-code').write_bytes(b'original')
            (src/'Linked.app/link').symlink_to(root)
            sizes={'MobileNotes.app':20<<20,'Big.app':2<<30,'Small.app':40<<20,'Linked.app':1}
            with patch.object(volume,'tree_usage',side_effect=lambda path,**kw:dict(allocation_estimate=sizes[path.name])):
                plan=apps.plan(src,root/'plan.json')
            self.assertEqual(plan['selected'],['MobileNotes.app','Small.app'])
            self.assertEqual(plan['allocation_bytes'],60<<20)
            self.assertFalse(plan['all_selected'])
            self.assertEqual((src/'MobileNotes.app/signed-code').read_bytes(),b'original')
    def test_empty_and_oversized_source_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'apps';src.mkdir()
            with self.assertRaises(ValueError):apps.plan(src,root/'plan.json')
            (src/'Big.app').mkdir()
            with patch.object(volume,'tree_usage',return_value=dict(allocation_estimate=apps.BUDGET+1)):
                with self.assertRaises(ValueError):apps.plan(src,root/'plan.json')
    def test_exact_upstream_transform_is_fail_closed(self):
        upstream=(Path(__file__).parent/'fixtures/myron-staged-apps-upstream.c').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            plan=Path(tmp)/'plan.json';plan.write_text(json.dumps(dict(build='24A446',selected=['MobileNotes.app'],allocation_bytes=20<<20)))
            code=apps.source(upstream,plan)
            self.assertIn('!strcmp(name,"MobileNotes.app")',code)
            self.assertIn('space->f_bavail <= 0',code)
            self.assertIn('mach_vm_allocate_kernel(map,&scratch,4096',code)
            self.assertIn('mach_vm_deallocate(map,scratch,4096)',code)
            self.assertIn('memcmp(bytes,expected,sizeof expected)',code)
            self.assertIn('VNOP_FSYNC(marker, MNT_WAIT, ctx)',code)
            with self.assertRaises(ValueError):apps.source(upstream.replace('O_CREAT | O_TRUNC','O_CREAT',1).replace('const uint32_t chunk = 1024 * 1024','const uint32_t chunk = 4096'),plan)
            plan.write_text(json.dumps(dict(build='24A446',selected=['../escape'],allocation_bytes=0)))
            with self.assertRaises(ValueError):apps.source(upstream,plan)
    def test_foreign_seed_never_creates_raw(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);foreign=root/'foreign';foreign.write_bytes(bytes(4096))
            with self.assertRaises(ValueError):seed.unpack(foreign,root/'raw')
            self.assertFalse((root/'raw').exists())
    @unittest.skipUnless(a.seed,'exact retained package input required')
    def test_real_seed_roundtrip_and_bit_flip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);report=seed.unpack(a.seed,root/'raw')
            self.assertEqual(report['logical_sha256'],seed.LOGICAL)
            with (root/'raw').open('rb') as stream:
                self.assertEqual(hashlib.file_digest(stream,'sha256').hexdigest(),seed.LOGICAL)
            bad=bytearray(a.seed.read_bytes());bad[-1]^=1;(root/'bad').write_bytes(bad)
            with self.assertRaises(ValueError):seed.unpack(root/'bad',root/'bad-raw')
            self.assertFalse((root/'bad-raw').exists())

if __name__=='__main__':unittest.main(argv=[sys.argv[0],*rest])
