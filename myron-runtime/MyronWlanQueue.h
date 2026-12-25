// SPDX-License-Identifier: GPL-2.0-only
// Included by the Myron build of PeachNet.c. The hardware worker serializes
// radio operations. net_lock protects their handoff to Apple's ioctl threads.
#ifndef MYRON_WLAN_QUEUE_H
#define MYRON_WLAN_QUEUE_H
#include "MyronWlanAssoc.h"

static unsigned myron_radio = 1;
static struct myron_assoc myron_attempt;
static uint64_t myron_queued, myron_running, myron_selected;
struct myron_completion {
    uint32_t code, size;
    uint8_t payload[MYRON_ASSOC_EVENT_BYTES];
};

static uint64_t myron_now(void)
{
    uint64_t ns;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000000u;
}

static void myron_collect(void *arg, uint32_t code, const uint8_t *body, uint32_t size)
{
    struct myron_completion *event = arg;
    event->code = code;
    event->size = size;
    if (size) memcpy(event->payload, body, size);
}

// Only call after dropping net_lock: kev may notify another client immediately.
static void myron_post(const struct myron_completion *event)
{
    if (event->code) myron_apple_join_result(event->payload, event->size);
}

static void myron_forget_request(void)
{
    volatile unsigned char *v = (void *)&net_request;
    for (size_t i = 0; i < sizeof(net_request); ++i) v[i] = 0;
}

static int myron_complete(uint64_t token, enum myron_assoc_signal action,
                          struct myron_completion *event)
{
    if (!myron_assoc_update(&myron_attempt, token, myron_now(), action,
            action == MYRON_ASSOC_PORT_AUTHORIZED, myron_collect, event)) return 0;
    net_info_data.result = myron_attempt.result;
    net_join_pending = 0;
    myron_selected = myron_running = myron_queued = 0;
    return 1;
}

static void myron_leave_locked(struct myron_completion *event)
{
    if (net_join_pending)
        (void)myron_complete(myron_running ? myron_running : myron_queued, MYRON_ASSOC_CANCEL, event);
    myron_forget_request();
    net_request.action = PeachControlLeave;
    net_leave_pending = 1;
    net_scan_pending = 0;
    net_snapshot.count = 0;
    net_snapshot.state = PeachNetRecovering;
    net_info_data.security = 0;
    memset(&net_info_data.current, 0, sizeof(net_info_data.current));
    if (net_info_data.result == MYRON_ASSOC_SUCCESS) net_info_data.result = MYRON_ASSOC_FAILED;
}

// Administrative power and the firmware's WMI ready bit are both required.
// A successful leave must drain before a later join is permitted.
int myron_net_power(unsigned on)
{
    struct myron_completion event = {0};
    lck_mtx_lock(&net_lock);
    int err = net_snapshot.state == PeachNetFailed || !net_info_data.powered ? ENXIO : 0;
    if (!err) {
        myron_radio = !!on;
        if (!on && !net_leave_pending &&
            (net_join_pending || net_scan_pending || net_online || net_snapshot.state == PeachNetHandshake))
            myron_leave_locked(&event);
        if (!on) net_snapshot.count = 0;
    }
    lck_mtx_unlock(&net_lock);
    myron_post(&event);
    return err;
}

static int myron_enqueue(const PeachNetRequest *request)
{
    struct myron_completion event = {0};
    int err = 0;
    lck_mtx_lock(&net_lock);
    if (net_snapshot.state == PeachNetFailed || !net_info_data.powered) err = ENXIO;
    else if (request->action == PeachControlLeave) {
        if (!net_leave_pending && net_snapshot.state != PeachNetReady)
            myron_leave_locked(&event);
    } else if (!myron_radio) err = ENETDOWN;
    else if (net_leave_pending || net_join_pending) err = EBUSY;
    else if (request->action == PeachControlScan && net_scan_pending) {
        // A single scan completion wakes all outstanding scan requests.
    } else if (net_request.action || net_scan_pending ||
               (net_snapshot.state != PeachNetReady && net_snapshot.state != PeachNetOnline)) err = EBUSY;
    else if (request->action == PeachControlJoin) {
        myron_queued = myron_assoc_begin(&myron_attempt, request->assoc_bytes,
                                         request->join.version, myron_now());
        if (!myron_queued) err = EINVAL;
        else {
            // Matching the SSID does not establish that this request was
            // authorized. The worker must select a BSS for this generation.
            net_request = *request;
            net_join_pending = 1;
            net_info_data.result = MYRON_ASSOC_PENDING;
            net_info_data.security = request->join.security;
            memset(&net_info_data.current, 0, sizeof(net_info_data.current));
            net_snapshot.state = PeachNetAssociating;
            net_snapshot.error = 0;
        }
    } else {
        net_request = *request;
        net_scan_pending = 1;
        if (net_snapshot.state != PeachNetOnline) net_snapshot.state = PeachNetScanning;
        net_snapshot.error = 0;
    }
    lck_mtx_unlock(&net_lock);
    myron_post(&event);
    return err;
}

// Called on the worker's normal poll path. No independent timer touches WMI.
int peach_net_take_request(PeachNetRequest *out)
{
    if (!out) return 0;
    struct myron_completion event = {0};
    lck_mtx_lock(&net_lock);
    if (net_join_pending && myron_complete(myron_running ? myron_running : myron_queued,
                                           MYRON_ASSOC_TICK, &event))
        myron_leave_locked(&event);
    unsigned action = net_request.action;
    if (action) {
        if (action == PeachControlJoin) {
            myron_running = myron_queued;
            myron_queued = 0;
        }
        *out = net_request;
        myron_forget_request();
    }
    lck_mtx_unlock(&net_lock);
    myron_post(&event);
    return action != 0;
}

// A passive rescan or a radio restart can outlive a join. Recheck the
// outstanding request under the same lock used by cancel and power-off.
int peach_net_selection(const PeachWmiBss *b, unsigned security)
{
    struct myron_completion event = {0};
    int selected = 0;
    lck_mtx_lock(&net_lock);
    if (myron_running && net_join_pending && !net_leave_pending && myron_radio) {
        if (myron_complete(myron_running, MYRON_ASSOC_TICK, &event))
            myron_leave_locked(&event);
        else {
            net_info_data.current = *b;
            net_info_data.security = security;
            myron_selected = myron_running;
            selected = 1;
        }
    }
    lck_mtx_unlock(&net_lock);
    myron_post(&event);
    return selected;
}

// The worker emits Online only after its TX port becomes authorized.
// Discard late success after cancellation, restart, failed teardown or timeout.
static unsigned myron_resolve(const PeachWmi *w, unsigned state, int error,
                              struct myron_completion *event)
{
    if (state == PeachNetFailed || (state == PeachNetRecovering && error)) {
        myron_forget_request();
        net_leave_pending = 0;
        net_snapshot.count = 0;
        if (net_info_data.result == MYRON_ASSOC_SUCCESS) net_info_data.result = MYRON_ASSOC_FAILED;
        if (net_join_pending)
            (void)myron_complete(myron_running ? myron_running : myron_queued,
                                 MYRON_ASSOC_REJECTED, event);
        return state;
    }
    if (net_leave_pending) {
        if (!net_request.action && state == PeachNetReady) net_leave_pending = 0;
        else return PeachNetRecovering;
    }
    if (myron_queued) return PeachNetAssociating;
    if (!myron_radio && state != PeachNetReady) return PeachNetRecovering;
    if (myron_running && (state == PeachNetOnline || state == PeachNetReady ||
                          state == PeachNetRecovering)) {
        const int authorized = myron_selected == myron_running &&
                               state == PeachNetOnline && !error && w && w->ready;
        enum myron_assoc_signal action = authorized ? MYRON_ASSOC_PORT_AUTHORIZED :
            (error == PeachMhiTimeout || error == ETIMEDOUT) ?
                MYRON_ASSOC_BACKEND_TIMEOUT : MYRON_ASSOC_REJECTED;
        (void)myron_complete(myron_running, action, event);
        if (state == PeachNetOnline && net_info_data.result != MYRON_ASSOC_SUCCESS) {
            myron_leave_locked(event);
            return PeachNetRecovering;
        }
    }
    if (state == PeachNetOnline && (!w || !w->ready || net_info_data.result != MYRON_ASSOC_SUCCESS))
        return PeachNetRecovering;
    if (state == PeachNetReady && !net_join_pending && net_info_data.result == MYRON_ASSOC_SUCCESS)
        net_info_data.result = MYRON_ASSOC_FAILED;
    return state;
}

static int myron_permit_data(void)
{
    lck_mtx_lock(&net_lock);
    int ok = net_interface && net_online && myron_radio && !net_leave_pending &&
             net_snapshot.state == PeachNetOnline;
    lck_mtx_unlock(&net_lock);
    return ok;
}
#endif
