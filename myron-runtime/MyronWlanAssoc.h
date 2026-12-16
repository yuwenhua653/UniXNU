// SPDX-License-Identifier: MIT
// Apple80211 association completion for iOS 27.0.1 (24A446).
// Wire layout reference: UniXNU/UniXNU-sheng f4461c03, package/WifiNet.cpp.
// One serialized station worker per interface. Tag work and timers with the
// token returned at acceptance. Do not infer the token on callback receipt.
// No requests, network identifiers or key material enter this adapter.
#ifndef MYRON_WLAN_ASSOC_H
#define MYRON_WLAN_ASSOC_H
#include <stdint.h>

enum {
    MYRON_ASSOC_LEGACY_BYTES = 592,
    MYRON_ASSOC_CURRENT_BYTES = 656,
    MYRON_ASSOC_TIMEOUT_MS = 30000,
    MYRON_ASSOC_EVENT_CODE = 9,
    MYRON_ASSOC_EVENT_BYTES = 540,
    MYRON_ASSOC_RESULT_OFFSET = 0x214,
    MYRON_ASSOC_VALID_OFFSET = 0x218
};

enum myron_assoc_signal {
    MYRON_ASSOC_TICK,
    MYRON_ASSOC_PORT_AUTHORIZED,
    MYRON_ASSOC_REJECTED,
    MYRON_ASSOC_KEY_REJECTED,
    MYRON_ASSOC_CANCEL,            // Includes disconnect and power-off.
    MYRON_ASSOC_BACKEND_TIMEOUT
};

enum myron_assoc_result {
    MYRON_ASSOC_PENDING = 0,
    MYRON_ASSOC_SUCCESS = 1,
    MYRON_ASSOC_FAILED = 2,
    MYRON_ASSOC_TIMEOUT = 9,
    MYRON_ASSOC_BAD_KEY = 21
};

// Zero once at interface creation. Keep the generation across radio resets.
// result remains available to the legacy Apple80211 result query (type 21).
struct myron_assoc {
    uint64_t generation;
    uint64_t started_ms;
    uint32_t active_bytes;
    uint32_t result;
};

// The outer transport supplies the actual 16-byte interface-name slot.
// This callback consumes the second vector synchronously, after state commit.
typedef void (*myron_assoc_post)(void *context, uint32_t code,
                                 const uint8_t *payload, uint32_t bytes);

static inline int myron_assoc_supported(uint32_t bytes, uint32_t version)
{
    return version == 1 && (bytes == MYRON_ASSOC_LEGACY_BYTES ||
                            bytes == MYRON_ASSOC_CURRENT_BYTES);
}

// Call only after a real station request has a reserved queue slot and any
// previous teardown drained. A zero return rejects without changing state.
static inline uint64_t myron_assoc_begin(struct myron_assoc *s, uint32_t bytes,
                                         uint32_t version, uint64_t now_ms)
{
    if (!s || s->active_bytes || !myron_assoc_supported(bytes, version) ||
        s->generation == UINT64_MAX || now_ms > UINT64_MAX - MYRON_ASSOC_TIMEOUT_MS)
        return 0;
    s->active_bytes = bytes;
    s->started_ms = now_ms;
    s->result = MYRON_ASSOC_PENDING;
    return ++s->generation;
}

// Use a monotonic millisecond clock. Send TICK at the deadline even without
// a firmware reply. At or after that deadline timeout wins. Success requires
// port authorization and an active link together. Never cache an earlier
// authorization observed while the link was down.
// Returns 1 for one dispatched completion, 0 for ignored or pending input.
static inline int myron_assoc_update(struct myron_assoc *s, uint64_t token,
                                     uint64_t now_ms, enum myron_assoc_signal signal,
                                     int link_up, myron_assoc_post post, void *context)
{
    if (!s || !post || !token || s->generation != token || !s->active_bytes ||
        now_ms < s->started_ms)
        return 0;
    uint32_t result;
    if (now_ms - s->started_ms >= MYRON_ASSOC_TIMEOUT_MS) {
        result = MYRON_ASSOC_TIMEOUT;
    } else {
        switch (signal) {
        case MYRON_ASSOC_PORT_AUTHORIZED:
            if (link_up != 1) return 0;
            result = MYRON_ASSOC_SUCCESS;
            break;
        case MYRON_ASSOC_REJECTED:
        case MYRON_ASSOC_CANCEL:
            result = MYRON_ASSOC_FAILED;
            break;
        case MYRON_ASSOC_KEY_REJECTED:
            result = MYRON_ASSOC_BAD_KEY;
            break;
        case MYRON_ASSOC_BACKEND_TIMEOUT:
            result = MYRON_ASSOC_TIMEOUT;
            break;
        default:
            return 0;
        }
    }

    const uint32_t bytes = s->active_bytes;
    s->result = result;
    s->active_bytes = 0;
    if (bytes == MYRON_ASSOC_CURRENT_BYTES) {
        // Both fields are little-endian u32. Supported results fit in one
        // byte. Leave unused attempt records and all reserved bytes cleared.
        uint8_t body[MYRON_ASSOC_EVENT_BYTES] = {0};
        body[MYRON_ASSOC_RESULT_OFFSET] = (uint8_t)result;
        body[MYRON_ASSOC_VALID_OFFSET] = 1;
        post(context, MYRON_ASSOC_EVENT_CODE, body, MYRON_ASSOC_EVENT_BYTES);
    } else {
        post(context, MYRON_ASSOC_EVENT_CODE, 0, 0);
    }
    return 1;
}
#endif
