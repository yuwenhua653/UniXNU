// SPDX-License-Identifier: MIT
// Keep only the completed Preferences samples that the existing capture worker
// already collected. No process walk or VM reads in the persistent log writer.
enum { MyronSettingsTimes = 6, MyronSettingsRuns = 2 };
struct myron_settings_sample {
    unsigned age, state, hint, error, peer_error, rate;
    int peer, hot_peer;
    uint64_t pc, lr, frames[6], hot_tid, hot_pc, hot_lr, hot_frames[3];
};
struct myron_settings_run {
    int pid;
    unsigned slide, next, count;
    uint64_t image, start;
    struct myron_settings_sample samples[MyronSettingsTimes], peak;
};
static struct myron_settings_run settings_runs[MyronSettingsRuns];

static void myron_observe_settings(const struct bt_main *main, const struct bt_hotrow *hot, uint64_t now) {
    static const unsigned seconds[] = {0, 5, 15, 30, 45, 60};
    struct myron_settings_run *run = NULL;
    for (unsigned i = 0; i < MyronSettingsRuns; ++i) {
        if (settings_runs[i].pid == main->pid || !settings_runs[i].pid) {
            run = &settings_runs[i];
            break;
        }
    }
    if (!run) return;
    if (!run->pid) {
        run->pid = main->pid;
        run->start = now;
        run->slide = main->slide;
    }
    if (!main->image_error && main->image) run->image = main->image;
    uint64_t ns = 0;
    if (now < run->start) return;
    absolutetime_to_nanoseconds(now - run->start, &ns);
    unsigned age = (unsigned)(ns / 1000000000);
    int timed = run->next < MyronSettingsTimes && age >= seconds[run->next];
    int peak = hot->tid && hot->rate > run->peak.rate;
    if (!timed && !peak) return;
    struct myron_settings_sample sample = {0};
    sample.age = age;
    sample.pc = main->entry.pc; sample.lr = main->entry.lr;
    sample.state = main->kstate; sample.hint = main->khint; sample.error = main->error;
    sample.peer = main->entry.peer; sample.peer_error = main->entry.peer_code;
    memcpy(sample.frames, main->frames, sizeof(sample.frames));
    sample.hot_tid = hot->tid; sample.rate = hot->rate;
    sample.hot_pc = hot->pc; sample.hot_lr = hot->lr; sample.hot_peer = hot->peer;
    memcpy(sample.hot_frames, hot->frames, sizeof(sample.hot_frames));
    if (timed) {
        run->samples[run->count++] = sample;
        // If the worker missed several deadlines, save its actual sample once.
        while (run->next < MyronSettingsTimes && age >= seconds[run->next]) ++run->next;
    }
    if (peak) run->peak = sample;
}

unsigned myron_settings_rows(unsigned index, char rows[][120], unsigned max) {
    if (index >= MyronSettingsRuns || !max ||
        __atomic_exchange_n(&trace_lock,1,__ATOMIC_ACQUIRE)) return 0;
    // The persistent log worker is the only reader. Keep its stack small.
    static struct myron_settings_run run;
    run = settings_runs[index];
    __atomic_store_n(&trace_lock,0,__ATOMIC_RELEASE);
    if (!run.count) return 0;
    unsigned used = 0;
    snprintf(rows[used++],120,"[Preferences first minute] pid=%d cache_slide=%x image=%llx samples=%u",
             run.pid,run.slide,(unsigned long long)run.image,run.count);
    for (unsigned i=0; i<run.count+(run.peak.rate!=0) && used+4<=max; ++i) {
        const struct myron_settings_sample *s = i<run.count ? &run.samples[i] : &run.peak;
        snprintf(rows[used++],120,"%s_s=%u main st=%x hint=%u peer=%d/e%u err=%u pc=%llx lr=%llx",
                 i<run.count?"sample":"peak",s->age,s->state,s->hint,s->peer,s->peer_error,s->error,
                 (unsigned long long)s->pc,(unsigned long long)s->lr);
        snprintf(rows[used++],120,"main_fp=%llx %llx %llx %llx %llx %llx",
                 (unsigned long long)s->frames[0],(unsigned long long)s->frames[1],(unsigned long long)s->frames[2],
                 (unsigned long long)s->frames[3],(unsigned long long)s->frames[4],(unsigned long long)s->frames[5]);
        if (!s->hot_tid) continue;
        snprintf(rows[used++],120,"hot tid=%llx switches_per_s=%u peer=%d pc=%llx lr=%llx",
                 (unsigned long long)s->hot_tid,s->rate,s->hot_peer,
                 (unsigned long long)s->hot_pc,(unsigned long long)s->hot_lr);
        snprintf(rows[used++],120,"hot_fp=%llx %llx %llx",(unsigned long long)s->hot_frames[0],
                 (unsigned long long)s->hot_frames[1],(unsigned long long)s->hot_frames[2]);
    }
    return used;
}
