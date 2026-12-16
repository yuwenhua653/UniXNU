// SPDX-License-Identifier: MIT
// Synthetic metadata only. Compile as C11 or C++17, no SDK or firmware needed.
#include "../myron-runtime/MyronWlanAssoc.h"
#include <stdio.h>
#include <stdlib.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed line %d: %s\n", __LINE__, #x); exit(1); } } while (0)

struct observer {
    struct myron_assoc *state;
    uint32_t request, expected, calls;
};

static void receive(void *ctx, uint32_t code, const uint8_t *p, uint32_t bytes)
{
    struct observer *o = (struct observer *)ctx;
    struct myron_assoc *s = o->state;
    CHECK(++o->calls == 1 && code == 9);
    CHECK(s->active_bytes == 0 && s->result == o->expected);
    // Reentry during notification cannot resolve the request a second time.
    CHECK(!myron_assoc_update(s, s->generation, UINT64_MAX, MYRON_ASSOC_CANCEL, 0, receive, ctx));
    if (o->request == 592) {
        CHECK(!p && !bytes);
    } else {
        CHECK(o->request == 656 && p && bytes == 540);
        for (uint32_t i = 0; i < bytes; ++i) {
            const uint32_t expected = i == 0x214 ? o->expected : (i == 0x218 ? 1u : 0u);
            CHECK(p[i] == expected);
        }
    }
}

static void lengths(void)
{
    struct myron_assoc s = {0, 0, 0, 2};
    for (uint32_t bytes = 0; bytes <= 1024; ++bytes) {
        for (uint32_t version = 0; version <= 2; ++version) {
            if (version == 1 && (bytes == 592 || bytes == 656)) continue;
            CHECK(!myron_assoc_begin(&s, bytes, version, 123));
        }
    }
    CHECK(!myron_assoc_begin(&s, UINT32_MAX, 1, 123));
    CHECK(!myron_assoc_begin(&s, 656, UINT32_MAX, 123));
    CHECK(!myron_assoc_begin(NULL, 656, 1, 123));
    CHECK(!myron_assoc_begin(&s, 656, 1, UINT64_MAX - 29999));
    CHECK(!s.active_bytes && !s.generation && !s.started_ms && s.result == 2);
}

static void drive(uint32_t bytes, enum myron_assoc_signal why,
                  uint32_t delay, uint32_t expected)
{
    struct myron_assoc s = {0, 0, 0, 0};
    struct observer o = {&s, bytes, expected, 0};
    const uint64_t start = 101;
    uint64_t token = myron_assoc_begin(&s, bytes, 1, start);
    CHECK(token && s.result == 0 && s.active_bytes == bytes);
    CHECK(!myron_assoc_begin(&s, bytes == 592 ? 656 : 592, 1, start + 1));
    CHECK(!myron_assoc_update(&s, token, start - 1, why, 1, receive, &o));
    CHECK(!myron_assoc_update(&s, token, start, why, 1, NULL, &o));
    CHECK(!myron_assoc_update(&s, 0, start, why, 1, receive, &o));
    CHECK(!myron_assoc_update(&s, token, start, MYRON_ASSOC_PORT_AUTHORIZED, 0, receive, &o));
    CHECK(!myron_assoc_update(&s, token, start, MYRON_ASSOC_PORT_AUTHORIZED, -1, receive, &o));
    CHECK(!myron_assoc_update(&s, token, start + 1, MYRON_ASSOC_TICK, 1, receive, &o));
    CHECK(!o.calls && s.result == 0 && s.generation == token && s.started_ms == start);
    CHECK(myron_assoc_update(&s, token, start + delay, why, 1, receive, &o));
    CHECK(!myron_assoc_update(&s, token, start + delay, why, 1, receive, &o));
    CHECK(!myron_assoc_update(&s, token, UINT64_MAX, MYRON_ASSOC_TICK, 1, receive, &o));
    CHECK(o.calls == 1 && s.result == expected);
}

static void switch_and_wrap(void)
{
    struct myron_assoc s = {UINT64_MAX - 2, 0, 0, 0};
    struct observer o = {&s, 656, 2, 0};
    uint64_t old = myron_assoc_begin(&s, 656, 1, 0);
    CHECK(old == UINT64_MAX - 1);
    CHECK(myron_assoc_update(&s, old, 1, MYRON_ASSOC_CANCEL, 0, receive, &o));
    CHECK(o.calls == 1 && s.result == 2);
    uint64_t current = myron_assoc_begin(&s, 592, 1, UINT64_MAX - 30000);
    CHECK(current == UINT64_MAX && !s.result);
    o.request = 592;
    o.expected = 9;
    o.calls = 0;
    CHECK(!myron_assoc_update(&s, old, UINT64_MAX - 1, MYRON_ASSOC_PORT_AUTHORIZED, 1, receive, &o));
    CHECK(!myron_assoc_update(&s, current, UINT64_MAX - 1, MYRON_ASSOC_TICK, 0, receive, &o));
    CHECK(!myron_assoc_update(&s, old, UINT64_MAX, MYRON_ASSOC_TICK, 1, receive, &o));
    CHECK(!o.calls && !s.result && s.active_bytes == 592);
    CHECK(myron_assoc_update(&s, current, UINT64_MAX, MYRON_ASSOC_TICK, 0, receive, &o));
    CHECK(o.calls == 1 && s.result == 9);
    CHECK(!myron_assoc_begin(&s, 592, 1, 1));
    CHECK(s.generation == UINT64_MAX && s.result == 9);
}

int main(void)
{
    lengths();
    for (uint32_t n = 592; n <= 656; n += 64) {
        drive(n, MYRON_ASSOC_PORT_AUTHORIZED, 29999, 1);
        drive(n, MYRON_ASSOC_PORT_AUTHORIZED, 30000, 9);
        drive(n, MYRON_ASSOC_PORT_AUTHORIZED, 30001, 9);
        drive(n, MYRON_ASSOC_TICK, 30000, 9);
        drive(n, MYRON_ASSOC_REJECTED, 3, 2);
        drive(n, MYRON_ASSOC_KEY_REJECTED, 3, 21);
        drive(n, MYRON_ASSOC_BACKEND_TIMEOUT, 3, 9);
        drive(n, MYRON_ASSOC_CANCEL, 3, 2);
    }
    switch_and_wrap();
    puts("PASS Myron 24A446 association callbacks, layout, ordering and deadlines");
    return 0;
}
