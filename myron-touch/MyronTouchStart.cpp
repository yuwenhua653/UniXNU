// SPDX-License-Identifier: GPL-2.0-only
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include <libkern/c++/OSMetaClass.h>

extern "C" {
extern kmod_info_t g_kernel_kmod_info;
kern_return_t OSKextLoadKextWithIdentifier(const char *);
void myron_battery_static_init() __asm__("__GLOBAL__sub_I_MyronBattery.cpp");
void myron_battery_worker(void *,wait_result_t);
void myron_battery_inactive(bool disabled);
void myron_digitizer_static_init() __asm__("__GLOBAL__sub_I_MyronDigitizer.cpp");
}

extern "C" bool myron_publish_digitizer();
extern "C" bool myron_publish_power_key();
static void startBattery()
{
    unsigned enabled=1;
    if (PE_parse_boot_argn("myron-battery",&enabled,sizeof enabled) && enabled!=1) {
        myron_battery_inactive(true);
        return;
    }
    // Register independently after the input devices. A battery failure
    // must not suppress either the digitizer or the physical key provider.
    void *handle=OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (handle) {
        myron_battery_static_init();
        if (OSMetaClass::postModLoad(handle)==KERN_SUCCESS) {
            thread_t worker;
            if (kernel_thread_start(myron_battery_worker,nullptr,&worker)==KERN_SUCCESS) {
                thread_deallocate(worker);
                return;
            }
        }
    }
    myron_battery_inactive(false);
}

static void startTouch(void *, wait_result_t)
{
    bool published = false;
    if (OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily") == KERN_SUCCESS) {
        void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
        if (handle) {
            myron_digitizer_static_init();
            if (OSMetaClass::postModLoad(handle) == KERN_SUCCESS) {
                published = myron_publish_digitizer();
                IOLog("myron-power: %s\n",myron_publish_power_key()?"HID power button published":"PMIC key unavailable");
            }
        }
    }
    IOLog("myron-touch: %s\n", published ? "FT3683 identified, digitizer started" : "digitizer startup failed");
    startBattery();
    thread_terminate(current_thread());
}
extern "C" void myron_touch_start()
{
    thread_t worker;
    if (kernel_thread_start(startTouch, nullptr, &worker) == KERN_SUCCESS)
        thread_deallocate(worker);
}
