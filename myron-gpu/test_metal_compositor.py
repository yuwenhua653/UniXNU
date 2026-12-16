#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host checks for the resolved myron Metal frontend. No Apple frameworks or GPU are simulated.

Run with --tree <resolved-userspace-root>. Add --objc for a Linux clang++ / GNU
libobjc callback test. The monitors and worker table are adapted from AdrenoMetal
545f65bf3395ad80407faffc13aec7bf98e458d9 and 401a23fe907da922bbab72b0ffb5d1fbb497e7f3.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile

SCHEDULING = r'''
// SPDX-License-Identifier: MIT
#include "RenderWorkerScheduling.h"
#include "bridge/NativeMetalObjects.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <thread>
namespace peer {
using mach_port_type_t=unsigned;
using mach_msg_type_number_t=unsigned;
using thread_t=unsigned;
using thread_policy_t=int*;
using boolean_t=int;
struct thread_time_constraint_policy_data_t { int period,computation; };
struct thread_extended_policy_data_t { int timeshare; };
struct thread_precedence_policy_data_t { int importance; };
enum { KERN_SUCCESS=0, FALSE=0, MACH_PORT_NULL=0, MACH_PORT_TYPE_SEND=1,
 THREAD_TIME_CONSTRAINT_POLICY=1, THREAD_EXTENDED_POLICY=2, THREAD_PRECEDENCE_POLICY=3,
 THREAD_TIME_CONSTRAINT_POLICY_COUNT=2, THREAD_EXTENDED_POLICY_COUNT=1,
 THREAD_PRECEDENCE_POLICY_COUNT=1, QOS_CLASS_USER_INTERACTIVE=10 };
static bool render=true;
static unsigned selfThread=1, qosCalls=0, portRights=0, getCalls=0, setCalls=0;
static int refuse=0;
static thread_time_constraint_policy_data_t tc[16]{};
static int ext[16]{},prec[16]{},policy[16]{};
static bool nativeIsRenderServer(){return render;}
static unsigned mach_task_self(){return 1;}
static unsigned mach_thread_self(){++portRights;return selfThread;}
static int mach_port_type(unsigned,unsigned,mach_port_type_t *kind){*kind=MACH_PORT_TYPE_SEND;return 0;}
static int mach_port_deallocate(unsigned,unsigned){assert(portRights);--portRights;return 0;}
using Ptr=unsigned*;
static unsigned threadNumbers[]={0,1,2,3,4,5,6,7};
static int qos(int q,int level){assert(q==QOS_CLASS_USER_INTERACTIVE && !level);++qosCalls;return 0;}
static int getScheduling(Ptr ref,int *p,sched_param *param) {
 *p=policy[*ref];param->sched_priority=prec[*ref];return 0;
}
static int setScheduling(Ptr ref,int p,const sched_param *param) {
 policy[*ref]=p;prec[*ref]=param->sched_priority;ext[*ref]=1;return 0;
}
static int thread_policy_get(thread_t th,int flavor,int *out,mach_msg_type_number_t *count,boolean_t *def) {
 assert(th && th<16);++getCalls;
 if(flavor==THREAD_TIME_CONSTRAINT_POLICY) {
   assert(*count==2);std::memcpy(out,&tc[th],sizeof(tc[th]));*def=tc[th].period==0;
 } else {
   assert(*count==1);*out=flavor==THREAD_EXTENDED_POLICY?ext[th]:prec[th];
 }
 return 0;
}
static int thread_policy_set(thread_t th,int flavor,int *in,mach_msg_type_number_t count) {
 assert(th && th<16);++setCalls;
 if(flavor==refuse){refuse=0;return 5;}
 if(flavor==THREAD_TIME_CONSTRAINT_POLICY){assert(count==2);std::memcpy(&tc[th],in,sizeof(tc[th]));}
 else if(flavor==THREAD_EXTENDED_POLICY){assert(count==1);ext[th]=*in;}
 else {assert(flavor==THREAD_PRECEDENCE_POLICY && count==1);prec[th]=*in;}
 return 0;
}
#define pthread_t Ptr
#define pthread_self() (&threadNumbers[selfThread])
#define pthread_mach_thread_np(ref) (*(ref))
#define pthread_set_qos_class_self_np qos
#define pthread_getschedparam getScheduling
#define pthread_setschedparam setScheduling
// INSERT_HOST
// INSERT_START
static unsigned ordinary=0,custom=0;
extern "C" NmbDevice *nmb_device_open(const char *,const char *) {++ordinary;return nullptr;}
extern "C" NmbDevice *nmb_device_open_with_worker_start(const char *,const char *,void(*setup)()) {
 ++custom;
 for(selfThread=1;selfThread<=2;selfThread++)setup();
 return nullptr;
}
static void openFrontend() {
 const char *loader="lib", *cache="cache";
 NmbDevice *gDevice=nullptr;
 // INSERT_OPEN
 (void)gDevice;
}
static void adopt(){
 // INSERT_ADOPT
}
int run(int argc,char **argv){
 assert(argc==2);
 const char *mode=argv[1];
 render=std::strcmp(mode,"client");
 openFrontend();
 if(!render) {
  assert(!custom && ordinary==1 && !portRights && !qosCalls);
  selfThread=5;tc[4]={60,15};gEncodeReference=&threadNumbers[4];adopt();
  assert(!tc[5].period && !setCalls && !getCalls);return 0;
 }
 assert(custom==1 && !ordinary && qosCalls==2 && portRights==2);
 selfThread=5;
 if(!std::strcmp(mode,"rt")) {
  adopt();assert(!setCalls);
  tc[4]={60,15};gEncodeReference=&threadNumbers[4];adopt();
  assert(tc[5].period==60 && tc[5].computation==15 && portRights==2);
  assert(tc[1].period==60 && tc[2].computation==15);
  unsigned sets=setCalls,gets=getCalls;adopt();assert(setCalls==sets && getCalls==gets);
  selfThread=3;renderWorkerStart();assert(tc[3].period==60 && qosCalls==3 && portRights==3);
 } else if(!std::strcmp(mode,"fixed")){
  policy[4]=SCHED_FIFO;prec[4]=42;gEncodeReference=&threadNumbers[4];
  ext[1]=7;prec[1]=13;refuse=THREAD_PRECEDENCE_POLICY;adopt();
  assert(ext[1]==7 && prec[1]==13 && ext[2]==1 && prec[2]==42);
  adopt();assert(ext[1]==1 && prec[1]==42);
 } else {
  assert(!std::strcmp(mode,"timeshare"));
  gEncodeReference=&threadNumbers[4];adopt();assert(!setCalls);
 }
 return 0;
}
}
int main(int argc,char **argv){return peer::run(argc,argv);}
'''
WORKER = r'''
// SPDX-License-Identifier: MIT
#include "RenderWorkerScheduling.h"
#include <cassert>
#include <set>
struct Host {
 using Thread=int;struct Policy{int priority=0;};
 static inline int self=1,releases=0,applies=0,fail=0;static inline bool ready=false;
 static inline std::set<int> dead;static inline int priorities[32]{};
 static int current(){return self;}
 static bool alive(int t){return !dead.count(t);}
 static void release(int){++releases;}
 static bool capture(int ref,Policy &p){if(!ready)return false;p.priority=ref;return true;}
 static bool apply(int t,const Policy &p){++applies;if(fail==t)return false;priorities[t]=p.priority;return true;}
};
int main(){
 render_scheduling::Workers<Host> workers;
 for(int t=1;t<=4;++t){Host::self=t;workers.add();}
 workers.adopt(54);assert(Host::applies==0);
 Host::ready=true;Host::fail=3;workers.adopt(54);
 assert(Host::priorities[1]==54 && Host::priorities[3]==0);
 Host::fail=0;workers.adopt(54);assert(Host::priorities[3]==54);
 int applied=Host::applies;workers.adopt(54);assert(Host::applies==applied);
 Host::dead.insert(2);Host::self=5;workers.add();assert(Host::priorities[5]==54 && Host::releases==1);
 Host::self=5;workers.add();assert(Host::releases==2);
 Host::self=6;workers.add();assert(Host::releases==3 && Host::priorities[6]==0);
 render_scheduling::Workers<Host> late;late.adopt(54);Host::self=7;late.add();assert(Host::priorities[7]==54);
}
'''
HOOK = r'''
use std::sync::{Arc,atomic::{AtomicUsize,Ordering}};
static COUNTS:[AtomicUsize;2]=[AtomicUsize::new(0),AtomicUsize::new(0)];
extern "C" fn first(){COUNTS[0].fetch_add(1,Ordering::SeqCst);}
extern "C" fn second(){COUNTS[1].fetch_add(1,Ordering::SeqCst);}
fn main(){
    let a=worker_start_hook(first);
    let b=worker_start_hook(second);
    assert!(!Arc::ptr_eq(&a,&b));
    let tasks:Vec<_>=(0..16).map(|_| std::thread::spawn(move || worker_start_hook(first))).collect();
    for task in tasks {let hook=task.join().unwrap(); assert!(Arc::ptr_eq(&a,&hook));hook();}
    b();
    assert_eq!(COUNTS[0].load(Ordering::SeqCst),16);
    assert_eq!(COUNTS[1].load(Ordering::SeqCst),1);
    let dropped=Arc::downgrade(&a);
    drop(a);
    assert!(dropped.upgrade().is_none());
    assert!(Arc::ptr_eq(&b,&worker_start_hook(second)));
    worker_start_hook(first)();
    assert_eq!(COUNTS[0].load(Ordering::SeqCst),17);
    println!("PASS repeated opens use the same live Arc, distinct callbacks remain separate, dropped callbacks are collectible");
}
'''
MONITOR = r'''
#include <atomic>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <initializer_list>
#include <mutex>
#include <new>
#include <thread>
extern "C" id class_createInstance(Class, unsigned long);
// Blocks stay on their creating stack; no peer copies or disposes a block.
extern "C" { void *_NSConcreteStackBlock[32]; }
extern "C" void _Block_object_assign(void *to, const void *from, int) {*(const void **)to=from;}
extern "C" void _Block_object_dispose(const void *, int) {}
using NSUInteger=unsigned long;
constexpr bool YES=true;
#define nil ((id)0)
struct Enumeration {NSUInteger state;id *itemsPtr;NSUInteger *mutationsPtr;NSUInteger extra[5];};
@protocol MTLCommandBuffer @end
using MTLCommandBufferHandler=void (^)(id<MTLCommandBuffer>);
__attribute__((objc_root_class))
@interface NSArray {
    Class isa;
@public
    id item;
    NSUInteger mutation;
}
+ (id)new;
- (void)addObject:(id)value;
- (id)copy;
- (void)removeAllObjects;
- (NSUInteger)countByEnumeratingWithState:(Enumeration *)state objects:(id *)objects count:(NSUInteger)count;
@end
@implementation NSArray
+ (id)new {return class_createInstance(self,0);}
- (void)addObject:(id)value {assert(!item);item=value;}
- (id)copy {NSArray *snapshot=[NSArray new];snapshot->item=item;return snapshot;}
- (void)removeAllObjects {item=(id)0;}
- (NSUInteger)countByEnumeratingWithState:(Enumeration *)state objects:(id *)objects count:(NSUInteger)count {
    (void)objects;(void)count;
    if(state->state || !item)return 0;
    state->state=1;state->itemsPtr=&item;state->mutationsPtr=&mutation;return 1;
}
@end
using NSMutableArray=NSArray;
struct Group {
    std::mutex lock;
    std::condition_variable changed;
    unsigned leaves=0;
};
static void dispatch_group_leave(Group *group) {
    std::lock_guard<std::mutex> guard(group->lock);++group->leaves;group->changed.notify_all();
}
using dispatch_queue_t=unsigned;
enum { QOS_CLASS_DEFAULT=1 };
struct FakeQueue {dispatch_queue_t completionQueue;};
static unsigned asyncCalls[3];
static dispatch_queue_t dispatch_get_global_queue(int qos, int flags){assert(qos==QOS_CLASS_DEFAULT && !flags);return 1;}
// Join before the caller returns to avoid retaining a stack block in the GNU peer.
// A callback taking the private lock will deadlock here if dispatch runs under it.
static void dispatch_async(dispatch_queue_t queue, void (^run)()){
    assert(queue==1 || queue==2);
    ++asyncCalls[queue];
    std::thread worker([run]{run();});worker.join();
}
struct CommitRecord {uint32_t index=0;uint64_t scheduledUs=0;};
static std::mutex gCommitLock;
static CommitRecord gCommitRing[32];
static uint64_t nowUs(){return 1;}
__attribute__((objc_root_class))
@interface NBCommandBuffer <MTLCommandBuffer> {
    Class isa;
@public
    std::mutex _callbackLock;
    std::atomic<bool> _schedulingDelivered;
    bool _completionDelivered, _scheduleRefused;
    FakeQueue _queue;
    NSArray *_completedHandlers;
    Group *_handlers;
    NSArray *_scheduledHandlers;
    Group *_schedulingHandlers;
}
+ (id)new;
- (uint64_t)committedUs;
- (uint32_t)commitIndex;
- (void)addScheduledHandler:(MTLCommandBufferHandler)block;
- (void)addCompletedHandler:(MTLCommandBufferHandler)block;
- (void)didSchedule;
- (void)testFinish;
@end
@implementation NBCommandBuffer
+ (id)new {return class_createInstance(self,0);}
- (uint64_t)committedUs{return 0;}
- (uint32_t)commitIndex{return 0;}
REGISTER_METHODS
METHOD
- (void)testFinish {
FINISH_FRAGMENT
 for(MTLCommandBufferHandler block in completedHandlers)block((id<MTLCommandBuffer>)self);
 dispatch_group_leave(_handlers);
}
@end
int main() {
    for(bool custom : {false,true}) for(bool refused : {false,true}) for(bool withHandler : {false,true}) {
        NBCommandBuffer *command=[NBCommandBuffer new];
        // GNU libobjc does not run Apple's Objective-C++ ivar constructors.
        new (&command->_callbackLock) std::mutex;
        new (&command->_schedulingDelivered) std::atomic<bool>(false);
        command->_completedHandlers=[NSArray new];
        Group finished;command->_handlers=&finished;
        command->_scheduledHandlers=[NSArray new];
        Group completed;command->_schedulingHandlers=&completed;
        std::atomic<unsigned> callbacks{0};auto calls=&callbacks;
        MTLCommandBufferHandler handler=^(id<MTLCommandBuffer> value) {
            // Acquiring the same private lock detects invocation under it.
            NBCommandBuffer *cb=(NBCommandBuffer *)value;
            std::lock_guard<std::mutex> guard(cb->_callbackLock);++*calls;
        };
        command->_queue.completionQueue=custom?2:0;
        asyncCalls[1]=asyncCalls[2]=0;
        if(withHandler)[command addScheduledHandler:handler];
        std::atomic<unsigned> done{0};auto count=&done;
        MTLCommandBufferHandler completion=^(id<MTLCommandBuffer> value){
            NBCommandBuffer *cb=(NBCommandBuffer *)value;
            std::lock_guard<std::mutex> guard(cb->_callbackLock);++*count;
        };
        [command addCompletedHandler:completion];
        bool returned=false;
        std::thread submit;
        @synchronized(command) {
            submit=std::thread([command,refused]{
                if(!refused)[command didSchedule];
                [command testFinish];
                [command didSchedule];  // duplicate notification after retirement
            });
            std::unique_lock<std::mutex> lock(finished.lock);
            returned=finished.changed.wait_for(lock,std::chrono::milliseconds(700),[&]{return finished.leaves==1;});
        }
        // Releasing the public monitor lets the old implementation unwind, so
        // the reproducer reports a failure rather than hanging the test runner.
        submit.join();
        if(!returned || completed.leaves!=1 || done!=1 || finished.leaves!=1 || !command->_completionDelivered || callbacks!=((withHandler && !refused)?1u:0u) || !command->_schedulingDelivered) {
            std::printf("FAIL caller-held monitor: handler=%d returned=%d callbacks=%u leaves=%u\n",
                withHandler,returned,callbacks.load(),completed.leaves);return 1;
        }
        assert(command->_scheduleRefused==refused);
        assert(!asyncCalls[1] && !asyncCalls[2]);
        [command addScheduledHandler:handler];
        [command addCompletedHandler:completion];
        assert(done==2 && callbacks==(refused?0u:1u+withHandler));
        assert(asyncCalls[1]==unsigned(!refused)+unsigned(!custom));
        assert(asyncCalls[2]==unsigned(custom));
    }
    std::puts("PASS caller-held monitor, early and late handlers, refusal, duplicate delivery, queue selection and lock re-entry");
}
'''


def section(src, begin, end):
    first = src.index(begin)
    return src[first:src.index(end, first)]


def check_inactive_colors(root):
    """Run the exact patched AIR attachment gate on small Rust peers before LTO."""
    translator = root/'.cache/gpu-reference/metal2vulkan'
    patch = root/'drivers/AdrenoMetal/bridge/patches/0006-metal2vulkan-myron-inactive-colors.patch'
    rel = 'crates/metal2vulkan/src/pipeline/compile.rs'
    def pinned(name):
        return subprocess.check_output(['git', '-C', translator, 'show', 'HEAD:'+name], text=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        source = tmp/rel
        source.parent.mkdir(parents=True)
        source.write_text(pinned(rel))
        subprocess.run(['git', 'init', '-q'], cwd=tmp, check=True)
        subprocess.run(['git', 'apply', patch.resolve()], cwd=tmp, check=True)
        compile_rs = source.read_text()
        assert 'color_inputs_attached(&specialized.spec, inputs)?;' in compile_rs
        assert 'color_inputs_attached(&spec, r.inputs)?;' in compile_rs
        gate = section(compile_rs, 'fn color_inputs_attached(', '\n}\n') + '\n}'
        assert gate.count('cfg!(target_os = "ios")') == 1
        gate = gate.replace('cfg!(target_os = "ios")', 'cfg!(myron_ios)')
        users = section(pinned('crates/metal2vulkan/src/lower/users.rs'),
                        'pub(crate) fn params_used(', '\n}\n') + '\n}'
        peer = r'''
use std::collections::{BTreeMap, BTreeSet};
#[derive(Clone, Copy, PartialEq)]
struct ColorAttachmentDescriptor(metal::PixelFormat, bool);
mod metal { #[derive(Clone, Copy, PartialEq)] pub enum PixelFormat { RGBA16Float, Other } }
impl ColorAttachmentDescriptor {
    fn new(fmt:metal::PixelFormat) -> Self { Self(fmt, false) }
}
struct Group { present: BTreeSet<u32> }
#[derive(Clone, Copy)]
struct Pass<'a> {
    color_group:Option<&'a Group>, rasterization_enabled:bool, raster_sample_count:u32,
    color_attachments:[Option<ColorAttachmentDescriptor>;8],
}
enum InputsFrom<'a> { Fragment(Pass<'a>), Other }
enum AbiInt { Const(u32) }
enum ParamRole { ColorInput{index:AbiInt}, Other }
struct Param { role:ParamRole, param:u32 }
struct Ep { params: Vec<Param> }
struct Module(Option<Function>);
impl Module { fn func(&self,_:u32)->Option<&Function>{self.0.as_ref()} }
struct Function { body:Option<Body> }
struct Body { insts:BTreeMap<u32,Inst> }
struct Inst {kind:Kind}
struct Kind(Vec<Value>);
#[derive(Clone, Copy)] enum Value { Arg(Arg), Other }
#[derive(Clone, Copy)] struct Arg(u32);
impl Arg { fn raw(self)->u32{self.0} }
impl Kind {fn for_each_value(&self,mut f:impl FnMut(Value)){for v in &self.0 {f(*v)}}}
mod air { pub struct Entry{pub(crate) module:crate::Module,pub(crate) func:u32,pub(crate) ep:crate::Ep} }
mod lower {pub mod users {use super::super::*;
USERS
}}
#[derive(Debug,PartialEq)] enum Error { InvalidDescriptor(DescriptorError) }
#[derive(Debug,PartialEq)] enum DescriptorError { ColorAttachment{index:u32,metal:MetalAnswer} }
#[derive(Debug,PartialEq)] enum MetalAnswer { NilWithError }
GATE
fn entry(index:u32, reads:Vec<Value>)->air::Entry {
    let inst=Inst{kind:Kind(reads)};
    let body=Body{insts:BTreeMap::from([(0,inst)])};
    let ep=Ep{params:vec![Param{role:ParamRole::Other,param:0},
        Param{role:ParamRole::ColorInput{index:AbiInt::Const(index)},param:7}]};
    air::Entry{module:Module(Some(Function{body:Some(body)})),func:0,ep}
}
fn main(){
    let mut pass=Pass{color_group:None,rasterization_enabled:true,raster_sample_count:1,
                      color_attachments:[None;8]};
    pass.color_attachments[0]=Some(ColorAttachmentDescriptor::new(metal::PixelFormat::RGBA16Float));
    let check=|e:&air::Entry,p:Pass<'_>|color_inputs_attached(e,InputsFrom::Fragment(p));
    let err=|index|Err(Error::InvalidDescriptor(DescriptorError::ColorAttachment{
        index,metal:MetalAnswer::NilWithError}));
    for index in [1,2] {
        let mut dead=entry(index,vec![Value::Arg(Arg(0)),Value::Other]);
        let live=entry(index,vec![Value::Arg(Arg(7))]);
        assert!(color_inputs_attached(&live,InputsFrom::Other).is_ok());
        assert_eq!(check(&dead,pass),if cfg!(myron_ios){Ok(())}else{err(index)});
        assert_eq!(check(&live,pass),err(index));
        let mut present=pass;
        present.color_attachments[index as usize]=pass.color_attachments[0];
        assert!(check(&live,present).is_ok());
        assert_eq!(check(&dead,Pass{raster_sample_count:4,..pass}),err(index));
        assert_eq!(check(&dead,Pass{rasterization_enabled:false,..pass}),err(index));
        let group=Group{present:BTreeSet::from([0])};
        assert_eq!(check(&dead,Pass{color_group:Some(&group),..pass}),err(index));
        let mut other=pass;
        other.color_attachments[3]=pass.color_attachments[0];
        assert_eq!(check(&dead,other),err(index));
        other=pass;other.color_attachments[0]=Some(ColorAttachmentDescriptor::new(metal::PixelFormat::Other));
        assert_eq!(check(&dead,other),err(index));
        other=pass;other.color_attachments[0].as_mut().unwrap().1=true;
        assert_eq!(check(&dead,other),err(index));
        dead.module=Module(Some(Function{body:None}));
        assert_eq!(check(&dead,pass),err(index));
        dead.module=Module(None);
        assert_eq!(check(&dead,pass),err(index));
    }
    assert_eq!(check(&entry(3,vec![]),pass),err(3));
    let mut mixed=entry(1,vec![Value::Arg(Arg(8))]);
    mixed.ep.params.push(Param{role:ParamRole::ColorInput{index:AbiInt::Const(2)},param:8});
    assert_eq!(check(&mixed,pass),err(if cfg!(myron_ios){2}else{1}));
}
'''.replace('USERS',users).replace('GATE',gate)
        path=tmp/'check.rs'
        path.write_text(peer)
        for cfg in ([], ['--cfg','myron_ios']):
            exe=tmp/'check'
            subprocess.run(['rustc','+1.98.0','--edition','2024','-D','warnings',*cfg,path,'-o',exe],check=True)
            subprocess.run([exe],check=True,timeout=10)
    print('PASS: inactive iOS auxiliary declarations, live fetch refusal and normal stage validation')


def check_iosurface(root, cxx):
    """Run the resolved target methods and the dynamic count override as C++."""
    import json
    metal = root/'drivers/AdrenoMetal'
    source = (metal/'NativeBridgeMetalFrontend.mm').read_text()
    recipe = (root/'scripts/build-adreno-metal-plugin.py').read_text()
    pin = json.loads((root/'scripts/data/gpu-metal-vulkan-inputs.json').read_text())
    if pin['translator']['commit'] != '46e7cc96a284150bdf19b4a6a7890b0a8bc0ef71':
        raise ValueError('Review IOSurface row and offset validation in the new runtime')
    if "'-DNATIVE_MYRON_IPHONE27=1'" not in recipe:
        raise ValueError('Missing target macro for the IOSurface methods')
    # Class methods copied from NBDeviceMethods win over class_addMethod.
    # Exercise both that path and the dynamic fallback with the same pitches.
    methods = section(source, '@implementation NBDeviceMethods\n', '\n@end')
    direct = section(methods, '- (NSUInteger)iosurfaceTextureAlignmentBytes', '\n#else')
    names = ('iosurfaceTextureAlignmentBytes', 'iosurfaceReadOnlyTextureAlignmentBytes')
    for name in names:
        direct = direct.replace('- (NSUInteger)' + name, 'NSUInteger ' + name + '()')
    policy = section(source, 'static constexpr NSUInteger kMyronIOSurfaceRowAlignment=', '\n#endif')
    installer = section(source, 'static void installAnswers(Class cls) {', '   gAnswers[sel]=value;')
    override = section(installer, '   if(kind==NMB_ANSWER_COUNT)value=myronSurfaceCount', '\n#endif')
    fixture = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
using NSUInteger=uint64_t;
enum {NMB_ANSWER_COUNT=1,NMB_ANSWER_FLAG=2};
POLICY
DIRECT
uint64_t installed(int kind,const char *name,uint64_t value) {
OVERRIDE
 return value;
}
int main(){
 assert(iosurfaceTextureAlignmentBytes()==16);
 assert(iosurfaceReadOnlyTextureAlignmentBytes()==16);
 const char *surface[]={"iosurfaceTextureAlignmentBytes","iosurfaceReadOnlyTextureAlignmentBytes"};
 const char *other[]={"minimumLinearTextureAlignmentForPixelFormat:","linearTextureAlignmentBytes",
  "deviceLinearTextureAlignmentBytes","deviceLinearReadOnlyTextureAlignmentBytes",
  "minimumTextureBufferAlignmentForPixelFormat:","iosurfaceTextureAlignmentBytes2"};
 const unsigned device[]={16,64,256,512};
 for(auto hw:device){
  for(auto name:surface){
   assert(installed(NMB_ANSWER_COUNT,name,hw)==16);
   assert(installed(NMB_ANSWER_FLAG,name,hw)==hw);
  }
  for(auto name:other)assert(installed(NMB_ANSWER_COUNT,name,hw)==hw);
 }
 struct Pitch {unsigned width,height,row;} glyphs[]={{72,52,288},{36,26,160},{38,38,160},{68,68,272}};
 for(auto g:glyphs){
  assert(g.row>=g.width*4 && g.row%64!=0 && g.height);
  assert(!(g.row%iosurfaceTextureAlignmentBytes()));
  assert(!(g.row%iosurfaceReadOnlyTextureAlignmentBytes()));
 }
 assert(284%iosurfaceTextureAlignmentBytes()!=0);
}
'''.replace('POLICY',policy).replace('DIRECT',direct).replace('OVERRIDE',override)
    with tempfile.TemporaryDirectory(prefix='myron-surface-') as tmp:
        src=Path(tmp)/'surface.cpp'
        src.write_text(fixture)
        subprocess.run([cxx,'-std=c++17','-Wall','-Wextra','-Werror',src,'-o',src.with_suffix('')],check=True)
        subprocess.run([src.with_suffix('')],check=True)
    print('PASS myron IOSurface selectors and dynamic counts, 288/160/272 B pitches, unchanged linear queries')


def test(root, out, cxx, rustc, objc):
    metal = root/'drivers/AdrenoMetal' if (root/'drivers/AdrenoMetal').is_dir() else root
    s = (metal/'NativeBridgeMetalFrontend.mm').read_text()
    cb = section(s, '@implementation NBCommandBuffer\n', '\n@end')
    if '@synchronized(self)' in cb or 'std::atomic<bool> _schedulingDelivered;' not in s:
        raise ValueError('command buffer uses its public monitor or unprotected scheduling state')
    for name in ('addScheduledHandler:', 'addCompletedHandler:', 'didSchedule {', 'finish {', 'fireEarly {'):
        method = section(cb, '- (void)' + name, '\n}')
        if '_callbackLock' not in method:
            raise ValueError('private lock missing in ' + name)
    if 'backboardd' not in (metal/'NativeRenderServer.h').read_text():
        raise ValueError('missing iOS render-server role')
    bridge = (metal/'bridge/NativeMetalObjects.rs').read_text()
    opened = section(bridge, 'pub unsafe extern "C" fn nmb_device_open(', '// What the runtime says')
    if not ('nmb_device_open_with_worker_start(loader, cache, None)' in opened
            and opened.index('options.worker_start = worker_start.map(worker_start_hook)')
            < opened.index('Device::system_default_with(&options)')):
        raise ValueError('missing callback handoff or changed default device')
    scheduling = SCHEDULING.replace('// INSERT_HOST',
        section(s, 'struct RenderSchedulingHost {', 'static EncodeThread &encodeThread()'))
    scheduling = scheduling.replace('// INSERT_START',
        section(s, 'static void renderWorkerStart()', 'extern "C" id native_bridge_metal_open('))
    scheduling = scheduling.replace('// INSERT_OPEN',
        section(s, 'gDevice=nativeIsRenderServer()?', '\n if(loader)gLoaderPath'))
    scheduling = scheduling.replace('// INSERT_ADOPT',
        section(s, '    encodeAdoptReference();', '    batchStage('))
    def compile_peer(name, text, modes, flags=()):
        source = out/name
        source.write_text(text)
        exe = source.with_suffix('')
        subprocess.run([cxx, '-std=c++17', '-pthread', '-Wall', '-Wextra', '-Werror',
                        '-I', metal, source, *flags, '-o', exe], check=True)
        for mode in modes:
            subprocess.run([exe, *mode], check=True, timeout=10)
    compile_peer('slots.cpp', WORKER, [()])
    compile_peer('scheduling.cpp', scheduling, [('client',), ('rt',), ('fixed',), ('timeshare',)])
    print('PASS worker registration, late adoption, retry, replacement, bounds, RT and fixed policy with rollback, client isolation')
    rust = section(bridge, 'fn worker_start_hook(', '\n}\n') + '\n}\n'
    (out/'hook.rs').write_text(rust + HOOK)
    subprocess.run([rustc, '--edition', '2024', '-D', 'warnings', out/'hook.rs', '-o', out/'hook'], check=True)
    subprocess.run([out/'hook'], check=True, timeout=10)
    if objc:
        # The GNU peer keeps all blocks on the test stack until its worker has joined.
        register = section(cb, '- (void)addScheduledHandler:', '// A drawable (RenderBox')
        if register.count('[block copy]') != 2:
            raise ValueError('both registration methods must copy the client block')
        monitor = MONITOR.replace('REGISTER_METHODS', register.replace('[block copy]', 'block'))
        monitor = monitor.replace('METHOD', section(cb, '- (void)didSchedule {', '\n// After completion'))
        monitor = monitor.replace('FINISH_FRAGMENT',
            section(cb, ' NSArray *completedHandlers;\n NSMutableArray *refusedHandlers', ' if(!watched.empty())'))
        compile_peer('monitor.mm', monitor, [()], ['-fblocks', '-fobjc-runtime=gcc', '-lobjc'])
    print('Host checks only. iOS build and phone execution unverified.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, required=True)
    parser.add_argument('--cxx', default='clang++')
    parser.add_argument('--rustc', default='rustc')
    parser.add_argument('--objc', action='store_true', help='Linux GNU libobjc with clang++')
    parser.add_argument('--iosurface-only', action='store_true', help='Only the staged iOS 27 row alignment checks')
    args = parser.parse_args()
    if args.iosurface_only:
        check_iosurface(args.tree.resolve(),args.cxx)
        raise SystemExit(0)
    with tempfile.TemporaryDirectory(prefix='myron-compositor-') as temp:
        test(args.tree.resolve(), Path(temp), args.cxx, args.rustc, args.objc)
