#!/usr/bin/env python3
"""Exercise actual upstream sampler code and Myron's nonblocking log adapter.

Kernel/VM APIs are substituted; this does not establish the phone's wait chain.
"""
import argparse,ast,os,subprocess,tempfile,json,hashlib
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--device',type=Path,required=True)
p.add_argument('--cc',default='clang')
p.add_argument('--zig',type=Path)
p.add_argument('--sanitize',action='store_true')
a=p.parse_args();device=a.device.resolve();package=device/'package'
cc=[str(a.zig.resolve()),'cc'] if a.zig else [a.cc]
flags=['-fsanitize=address,undefined','-fno-omit-frame-pointer'] if a.sanitize else []
def literals(path):
    tree=ast.parse(path.read_text());result={}
    for n in tree.body:
        if isinstance(n,ast.Assign) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str):
            for target in n.targets:
                if isinstance(target,ast.Name):result[target.id]=n.value.value
    return result

with tempfile.TemporaryDirectory() as tmp:
    out=Path(tmp)
    def run(name,source,extra=()):
        c=out/(name+'.c');exe=out/(name+('.exe' if os.name=='nt' else ''))
        c.write_text(source)
        subprocess.run(cc+['-std=c11','-Wall','-Wextra','-Werror','-Wno-unused-function','-Wno-ignored-attributes',
            '-O1','-UNDEBUG','-g','-I',str(package)]+flags+list(extra)+[str(c),'-o',str(exe)],check=True,timeout=90)
        r=subprocess.run([str(exe)],check=True,capture_output=True,text=True,timeout=30)
        print(r.stdout.splitlines()[-1])
    for kind,name in [('process','BootProcessProbe.c'),('ui','BootUiTraceProbe.c')]:
        fixture=literals(Path(__file__).parent/'process-trace-reference'/('check-boot-'+('process-probe' if kind=='process' else 'ui-trace')+'.py'))
        source=(package/name).read_text();main=fixture['main'];prefix=fixture['prefix']
        if kind=='process':
            body=source[source.index('char boot_process_rows'):]
            main=main.replace('boot_process_capture();','capture_and_snapshot();').replace(
                'static void capture_and_snapshot(void){capture_and_snapshot();','static void capture_and_snapshot(void){boot_process_capture();')
            handover=r'''
 follow_enabled=0;follow_pid[0]=follow_pid[1]=0;targets[4]="Setup";trace_slot[4]=1;preferences_seen=0;
 procs[0]=(struct proc){"Setup",71,&task};procs[1]=(struct proc){"Preferences",73,&task};procCount=2;
 unsigned focus_calls=trace_calls[4];capture_and_snapshot();
 assert(strstr(boot_process_rows[4],"Setup p71") && trace_calls[4]==focus_calls+1);
 capture_and_snapshot();
 assert(strstr(boot_process_rows[4],"Preferences p73") && trace_calls[4]==focus_calls+2);
'''
            main=main.replace('puts("PASS:',handover+'puts("PASS:',1)
        else:
            body=source[source.index('static struct bt_entry samples'):source.index('// One kernel thread found')]
            # Upstream's main-thread formatter gained a kernel-state row. Keep
            # the existing bounds and frame tests, accounting for that new row.
            main=main.replace('got==6&&strstr(live.rows[0]', 'got==7&&strstr(live.rows[0]')
            main=main.replace('strstr(live.rows[5],"STKS#1 x2 p-1")','strstr(live.rows[5],"STKS kern st=")&&strstr(live.rows[6],"STKS#1 x2 p-1")')
            prefix+='#define VM_KERNEL_UNSLIDE(x) (x)\n#define VM_KERNEL_UNSLIDE_OR_PERM(x) (x)\n'

            # Match the two guarded task fields in the pinned XNU task.h.
            prefix=prefix.replace('struct task {bool busy;', 'struct task {bool busy, frozen, changing_freeze_state;')
            checks=r"""
 {
  setup(1);image_present=true;
  struct space frozen_space={.owner=&task};task.itk_space=&frozen_space;
  for(unsigned flags=1;flags<=3;++flags) {
   task.frozen=(flags&1)!=0;task.changing_freeze_state=(flags&2)!=0;
   boot_ui_trace_begin();boot_ui_trace_task(&task,4,330,"Preferences",0x25f8000);boot_ui_trace_publish();
   assert(!task.busy && interrupts && !map.refs && !frozen_space.refs);
   assert(!published.threads && !published_main[3].pid && !settings_runs[0].count);
  }
  task.frozen=false;task.changing_freeze_state=false;
  boot_ui_trace_begin();boot_ui_trace_task(&task,4,330,"Preferences",0x25f8000);boot_ui_trace_publish();
  assert(!task.busy && interrupts && !map.refs && !frozen_space.refs);
  assert(published.threads==1 && settings_runs[0].pid==330 && settings_runs[0].count==1);
  assert(settings_runs[0].image==0x118ce8000);
  memset(settings_runs,0,sizeof(settings_runs));
 }
 {
  struct bt_main settings={0}; struct bt_hotrow active={0};
  char history[40][120]; const uint64_t base=10000;
  settings.pid=73;settings.slide=0x123;settings.image=0x2000;
  settings.entry.peer=31;settings.entry.pc=0x3456;settings.frames[1]=0xabcd;
  active.tid=91;active.rate=85;active.pc=0x4567;active.frames[0]=0x789a;
  for(unsigned s=0;s<=70;s+=2) {
   if(s==44)active.rate=210;
   myron_observe_settings(&settings,&active,base+(uint64_t)s*1000000000);
  }
  assert(settings_runs[0].count==6 && settings_runs[0].peak.age==44);
  assert(settings_runs[0].samples[1].age==6 && settings_runs[0].samples[5].age==60);
  boot_ui_trace_begin();boot_ui_trace_publish();
  unsigned nh=myron_settings_rows(0,history,40);
  assert(nh==29 && strstr(history[0],"pid=73") && strstr(history[1],"peer=31"));
  assert(strstr(history[25],"peak_s=44") && strstr(history[27],"switches_per_s=210"));
  assert(!myron_settings_rows(2,history,40));
  trace_lock=1;assert(!myron_settings_rows(0,history,40));trace_lock=0;
  settings.pid=74;myron_observe_settings(&settings,&active,base);
  myron_observe_settings(&settings,&active,base+61000000000ull);
  assert(settings_runs[1].count==2 && settings_runs[1].samples[1].age==61);
  settings.pid=75;myron_observe_settings(&settings,&active,base);
  assert(settings_runs[0].pid==73 && settings_runs[1].pid==74);
 }
 {
  struct bt_entry sample={0};
  struct bt_hotrow hot={0};
  sample.frames[BT_FRAMES-1]=0x170001000;
  bt_hot_frames(&hot,&sample,NULL); // No remote read on a completed walk.
  assert(hot.frames[BT_HOT_FRAMES-1]==0x170001000);
  char report[16][120];
  memset(&published,0,sizeof(published));
  memset(&published_main[3],0,sizeof(published_main[3]));
  strcpy(published_names[3],"Setup");
  published.count=1;struct bt_entry *worker=&published.entries[0];
  worker->role='U';worker->index=5;worker->count=1;worker->frames[0]=0x1234;
  worker->tid=19;worker->state=1;worker->hint=16;worker->cpu_ticks=0x4242;worker->switches=12;
  unsigned n=boot_ui_trace_role_rows(3,report,16,2);
  int seen=0;for(unsigned i=0;i<n;i++)seen+=strstr(report[i],"sched tid=13 st=1 hint=16 ticks=4242 switches=12")!=NULL;
  assert(seen==1);
  worker->count=2;
  n=boot_ui_trace_role_rows(3,report,16,2);
  for(unsigned i=0;i<n;i++)assert(!strstr(report[i],"sched tid="));
 }
"""
            main=main.replace('int main(void){','int main(void){'+checks,1)

        run(kind,prefix+body+main,['-pthread'] if kind=='ui' else [])
    body=(package/'MyronProcessLog.c').read_text().replace('#include <kern/misc_protos.h>','#include <stdio.h>')
    main=r'''
#include <assert.h>
char boot_process_rows[10][120];
volatile unsigned boot_process_passes,boot_process_seen,boot_process_attempts,boot_process_busy;
volatile unsigned boot_ui_trace_phase,boot_ui_trace_index;
static unsigned sampled,calls,scenario;
void boot_process_snapshot(void){++sampled;}
unsigned myron_settings_rows(unsigned r,char rows[][120],unsigned max){
 assert(r<2 && rows && max==40);return 0;
}
unsigned boot_ui_trace_role_rows(unsigned r,char rows[][120],unsigned max,unsigned detail){
 assert(r<4 && max==40 && detail==2);++calls;if(scenario)return 0;
 for(unsigned i=0;i<40;++i){memset(rows[i],'x',119);rows[i][119]=0;}return 40;
}
int main(void){
 char buffer[24578];memset(boot_process_rows,'y',sizeof boot_process_rows);
 for(unsigned i=0;i<10;++i)boot_process_rows[i][119]=0;
 boot_process_passes=33;boot_process_attempts=34;boot_process_busy=1;boot_ui_trace_phase=4;
 assert(!myron_process_snapshot(NULL,10));
 for(size_t cap=0;cap<=sizeof(buffer)-1;++cap){
  memset(buffer,'Z',sizeof buffer);size_t n=myron_process_snapshot(buffer,cap);
  assert(buffer[cap]=='Z');assert(!cap || (n<cap && buffer[n]==0));
 }
 size_t n=myron_process_snapshot(buffer,sizeof(buffer));assert(n<24576);
 assert(strstr(buffer,"passes=33")&&strstr(buffer,"busy=1")&&strstr(buffer,"role 3"));
 scenario=1;myron_process_snapshot(buffer,sizeof(buffer));
 assert(strstr(buffer,"no completed stack rows")&&sampled&&calls);
 puts("PASS: actual log adapter; every capacity 0..24577, immutable complete snapshots, four roles, stale/busy markers and no user/task/process reads");
}
'''
    run('adapter',body+main)
    worker=(package/'BootProcessWorker.c').read_text()
    assert 'kernel_thread_start_priority(capture_worker' in worker
    assert 'if (nprocs > 0) boot_process_capture();' in worker
    log=(device.parent/'sm8850/drivers/NativeUfs/MyronBootLog.h').read_text()
    assert 'boot_process_capture(' not in log and 'boot_ui_trace_task(' not in log
    assert log.index('myron_process_snapshot((char *)slot+prefix')<log.index('size_t n=myron_boot_log_snapshot(')
    assert '24576' in log
    for arg in ('boot-ui-trace=1','boot-ui-focus3=chronod','boot-ui-focus4=Setup'):
        assert arg in (device/'boot_assets.py').read_text()
    print('PASS: separate worker, bounded retained stack section and required boot arguments; device execution unverified')
