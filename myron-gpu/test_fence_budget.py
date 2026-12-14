"""Exercise the actual Darwin wait functions with a deterministic clock and transport."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def check(mesa, cxx='c++'):
    text = (Path(mesa)/'src/freedreno/vulkan/tu_knl_darwin.cc').read_text()
    def function(name):
        start = text.index('static VkResult\n' + name + '(')
        return text[start:text.index('\n}', start)+2]+'\n'
    harness = r"""
#include <cassert>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <pthread.h>
#include <time.h>
enum VkResult { VK_SUCCESS, VK_TIMEOUT, VK_ERROR_DEVICE_LOST };
enum vk_sync_wait_flags { VK_SYNC_WAIT_ANY=1, VK_SYNC_WAIT_PENDING=2 };
enum { DARWIN_SYNC_SIGNALED, DARWIN_SYNC_FENCE, DARWIN_SYNC_UNSIGNALED };
struct vk_device {};
struct tu_device { vk_device vk; pthread_mutex_t submit_mutex; pthread_cond_t timeline_cond; };
struct vk_sync {};
struct vk_darwin_sync { vk_sync vk; int state; uint32_t fence; };
struct vk_sync_wait { vk_sync *sync; };
#define container_of(p,t,f) reinterpret_cast<t *>(p)
using kern_return_t = int;
enum { KERN_SUCCESS=0, kIOReturnTimeout=1, NativeAdrenoMethodWaitFence=6 };
struct NativeAdrenoAbiWaitFence { uint64_t fence,timeout_ns; };
static uint64_t now, last_slice;
static unsigned calls,sleep_us,ready,fault,retired;
static uint64_t os_time_get_nano(){ return now; }
static void fake_sleep(unsigned us){ assert(us>0 && us<=200);sleep_us+=us;now+=us*1000; }
#define usleep fake_sleep
static int dw_call(int op, NativeAdrenoAbiWaitFence *p, size_t n, void *, size_t) {
 assert(op==6 && n==sizeof(*p)); ++calls;
 last_slice=p->timeout_ns;
 if (p->fence==fault) return 2;
 if (p->fence==ready) return KERN_SUCCESS;
 now+=last_slice;
 return kIOReturnTimeout;
}
static VkResult dw_status_to_vk(tu_device *,int status,const char *) {
 assert(status==2); return VK_ERROR_DEVICE_LOST;
}
static VkResult darwin_collect_retired(tu_device *){ ++retired; return VK_SUCCESS; }
""" + ''.join(map(function, ['dw_wait_fence_raw', 'dw_wait_fence_locked_free',
                              'darwin_sync_wait', 'vk_darwin_sync_wait_many'])) + r"""
int main(){
 tu_device dev{};
 vk_darwin_sync a{{},DARWIN_SYNC_FENCE,1}, b{{},DARWIN_SYNC_FENCE,2};
 vk_sync_wait w[]={{&a.vk},{&b.vk}};
 auto wait=[&](uint32_t count,uint64_t end,vk_sync_wait_flags flags=VK_SYNC_WAIT_ANY){
  calls=sleep_us=retired=0; now=100;
  return vk_darwin_sync_wait_many(&dev.vk,count,w,flags,end);
 };
 assert(wait(2,0)==VK_TIMEOUT && calls==2 && !sleep_us && !retired);
 ready=2;
 assert(wait(2,UINT64_MAX)==VK_SUCCESS && calls==2 && !sleep_us && retired==1);
 ready=0;fault=1;
 assert(wait(2,500000)==VK_ERROR_DEVICE_LOST && calls==1 && !sleep_us && !retired);
 fault=0;
 assert(wait(2,50100)==VK_TIMEOUT && sleep_us==50 && calls==4);
 assert(wait(1,30100)==VK_TIMEOUT && calls==1 && last_slice==30000 && !sleep_us);
 assert(wait(1,1400100)==VK_TIMEOUT && calls==2 && last_slice==400000 && !sleep_us);
 ready=1;
 assert(wait(1,UINT64_MAX)==VK_SUCCESS && last_slice==1000000 && retired==1);
 assert(wait(2,0,VK_SYNC_WAIT_PENDING)==VK_SUCCESS && !calls);
 assert(wait(2,0,static_cast<vk_sync_wait_flags>(0))==VK_TIMEOUT && calls==2 && retired==1);
 a.state=DARWIN_SYNC_UNSIGNALED; ready=2;
 assert(wait(2,0)==VK_SUCCESS && calls==1 && retired==1);
 a.state=DARWIN_SYNC_SIGNALED;
 assert(wait(2,0)==VK_SUCCESS && !calls && !retired);
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)/'fence.cc'
        p.write_text(harness)
        binary = p.with_suffix('')
        subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
                        str(p), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
    print('PASS: fence budgets, WAIT_ANY probes, error handling and retirement')


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('--mesa', required=True, type=Path)
    args.add_argument('--cxx', default='c++')
    opt = args.parse_args()
    check(opt.mesa, opt.cxx)
