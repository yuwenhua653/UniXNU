// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
struct MyronGpuRuntime {
    uint32_t available, opens, calls, selector, status, mailbox, inflight;
    uint32_t submitted, retired, poisoned;
    uint32_t pool[8], clients[7][6], methods[20][4];
    uint64_t waits[4];
    uint32_t overflow[4];
    struct Client {char name[20]; uint32_t opens,refused,closes,slot,peak_mib,last_refusal;} owners[8];
    struct Views {uint32_t cpu,created,reused,failed,last,bytes,spans,ms;uint8_t query,info;} views[8];
    // Mercury, Aegir, Collections, Gradient, Photos, SBRendererService.
    // Saturating byte counters keep the fixed-size crash snapshot bounded.
    struct Renderer {uint8_t opens,refused,retry,full,core,scope,query,info,cpu;} renderers[6];
    uint32_t failure_ms[4],short_polls[2];
    struct Failure {char name[20],text[64];} failures[4];
};
extern "C" void myron_gpu_runtime(MyronGpuRuntime *);
