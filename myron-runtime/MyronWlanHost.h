// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
#include <stddef.h>

int myron_wlan_pread(const char *, uint64_t, void *, size_t, uint64_t *);
void myron_wlan_firmware_release(void);
void myron_wlan_progress(unsigned, int, unsigned, unsigned);
void myron_wlan_ioctl(unsigned, int, int);
void myron_wlan_event_error(void);
uintptr_t myron_wlan_map(uint64_t, size_t);
uintptr_t myron_wlan_dma(size_t, uint64_t *);
uint64_t myron_wlan_page(uintptr_t);
void myron_wlan_free(void *, size_t);
void myron_wlan_lock(unsigned);
void myron_wlan_unlock(unsigned);
