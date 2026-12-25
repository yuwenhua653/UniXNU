// SPDX-License-Identifier: BSD-2-Clause-Patent
// This header is included only by the verified NativeUfs root translation unit.
// The serial WLAN worker owns this snapshot from init to release. There is no
// file descriptor, path traversal, partition write, or DMA exposure to the radio.
#pragma once
#include <sys/errno.h>

namespace MyronWlanFirmware {
enum : unsigned { block = 4096, imageBlocks = 40960, maxEntries = 256,
                  entryBytes = 128, tableBytes = maxEntries * entryBytes,
                  scratchBytes = 2 * block + 2 * tableBytes };
struct File {
    char name[48];
    uint32_t first, bytes;
    uint8_t digest[32];
};
#include "MyronWlanManifest.h"
static_assert(sizeof(files) / sizeof(files[0]) == 6, "P11U firmware set");
static_assert(cacheBytes <= 8u * 1024 * 1024, "firmware memory bound");
static_assert(unsigned(kDataMax) >= block, "UFS read chunk");

// No static firmware buffers. Read exactly one six-file snapshot and never
// fetch a second copy after validating a digest.
static uint8_t *snapshot;

// These fields are published once at root start. Runtime transport health
// can change on another thread, so only inspect it while holding the lock.
static bool published() {
    return myron_root_start_ready == 1 && gStoreGeometry.valid &&
           gHost.lock && gHost.virt;
}

// READ CAPACITY(16) uses the same host bounce page as hostRead4k. Protect
// both the command and result copy. A secondary LUN can start with UNIT
// ATTENTION after reset. Never retry a transport failure or a poisoned bus.
static int capacity(uint8_t lun, uint64_t &last) {
    if (!published()) return EAGAIN;
    const uint8_t cmd[16] = {0x9e,0x10,0,0,0,0,0,0,0,0,0,0,0,32,0,0};
    int result = EIO;
    IOLockLock(gHost.lock);
    for (unsigned retry = 0; retry < 2 && gHost.ready && !gHost.poisoned; ++retry) {
        uint32_t scsi = 0;
        const IOReturn rc = hostScsi(lun, cmd, sizeof(cmd), true, 32, 1000000, &scsi);
        if (rc == kIOReturnNotReady && scsi == 2 && (gRootDiagnostic.sense >> 16) == 6)
            continue;
        if (rc != kIOReturnSuccess || scsi) break;
        const uint8_t *p = gHost.virt + kDataOffset;
        last = (uint64_t(loadBe32(p)) << 32) | loadBe32(p + 4);
        result = (loadBe32(p + 8) == block && last >= imageBlocks && last <= UINT32_MAX)
               ? 0 : EINVAL;
        break;
    }
    IOLockUnlock(gHost.lock);
    return result;
}

static bool read(uint8_t lun, uint64_t last, uint64_t at, unsigned n, uint8_t *out) {
    if (!out || !n || at > last || n - 1 > last - at) return false;
    while (n) {
        const unsigned take = n > unsigned(kDataMax) / block ? unsigned(kDataMax) / block : n;
        // NativeUfs owns gHost.lock through hostScsi and the bounce copy.
        // Never take it recursively or hold it during hashing or allocation.
        if (hostRead4k(lun, at, take, out) != kIOReturnSuccess) return false;
        at += take;
        n -= take;
        out += take * block;
    }
    return true;
}

static bool header(const uint8_t *p, uint64_t own, uint64_t peer) {
    const uint32_t len = le32(p + 12);
    return le64(p) == 0x5452415020494645ULL && le32(p + 8) == 0x10000 &&
           len >= 92 && len <= block && !le32(p + 20) &&
           le32(p + 16) == rootCrc32(p, len, true) && le64(p + 24) == own &&
           le64(p + 32) == peer && rootEntryUsed(p + 56);
}

static bool nameIs(const uint8_t *entry, const char *name) {
    for (unsigned i = 0; i < 36; ++i) {
        if (entry[56 + 2 * i] != uint8_t(name[i]) || entry[57 + 2 * i]) return false;
        if (!name[i]) return true;
    }
    return false;
}

// Only primary/backup GPT headers and arrays are read until all partition
// bounds, GUIDs, overlap and slot names have been checked. Never use a
// userspace-supplied offset or infer the modem from a partition number.
static int partitions(uint8_t lun, uint64_t last, uint8_t *work, uint64_t (&slots)[2]) {
    uint8_t *h = work, *b = h + block, *entries = b + block, *mirror = entries + tableBytes;
    if (!read(lun, last, 1, 1, h) || !read(lun, last, last, 1, b)) return EIO;
    if (!header(h, 1, last) || !header(b, last, 1) ||
        memcmp(h + 40, b + 40, 32) || memcmp(h + 80, b + 80, 12)) return EINVAL;
    const uint64_t lo = le64(h + 40), hi = le64(h + 48);
    const uint64_t a = le64(h + 72), z = le64(b + 72);
    const uint32_t count = le32(h + 80);
    if (!count || count > maxEntries || le32(h + 84) != entryBytes) return EINVAL;
    const unsigned bytes = count * entryBytes, blocks = (bytes + block - 1) / block;
    if (a < 2 || a > 64 || lo < a + blocks || hi < lo || hi >= last ||
        z <= hi || z >= last || blocks > last - z) return EINVAL;
    if (!read(lun, last, a, blocks, entries) || !read(lun, last, z, blocks, mirror)) return EIO;
    if (rootCrc32(entries, bytes) != le32(h + 88) || memcmp(entries, mirror, bytes))
        return EINVAL;
    if (!lun && (gStoreGeometry.headerCrc != le32(h + 16) ||
                 gStoreGeometry.entriesCrc != le32(h + 88))) return EINVAL;
    for (unsigned i = 0; i < count; ++i) {
        const uint8_t *entry = entries + i * entryBytes;
        if (!rootEntryUsed(entry)) continue;
        const uint64_t start = le64(entry + 32), end = le64(entry + 40);
        if (start < lo || end < start || end > hi || !rootEntryUsed(entry + 16)) return EINVAL;
        for (unsigned j = 0; j < i; ++j) {
            const uint8_t *other = entries + j * entryBytes;
            if (!rootEntryUsed(other)) continue;
            if (!memcmp(other + 16, entry + 16, 16) ||
                (start <= le64(other + 40) && le64(other + 32) <= end)) return EINVAL;
        }
        const unsigned s = nameIs(entry, "modem_a") ? 0 : nameIs(entry, "modem_b") ? 1 : 2;
        if (s == 2) continue;
        if (slots[s] || end - start + 1 != imageBlocks) return EINVAL;
        slots[s] = start;
    }
    return slots[0] || slots[1] ? 0 : ENOENT;
}

static int loadSlot(uint8_t lun, uint64_t last, uint64_t first, uint8_t *base) {
    if (!first || first > last || imageBlocks - 1 > last - first) return EINVAL;
    unsigned used = 0;
    for (const File &file : files) {
        if (!file.bytes || file.bytes > cacheBytes - used) return EINVAL;
        const unsigned n = (file.bytes + block - 1) / block;
        if (file.first >= imageBlocks || n > imageBlocks - file.first ||
            n > (cacheBytes - used) / block) return EINVAL;
        if (!read(lun, last, first + file.first, n, base + used)) return EIO;
        uint8_t digest[32] = {};
        if (!vr_xnu_crypto.sha256(base + used, file.bytes, digest) ||
            memcmp(digest, file.digest, sizeof(digest))) return EACCES;
        used += n * block;
    }
    return used == cacheBytes ? 0 : EINVAL;
}

// Myron normally stores A/B firmware on a separate UFS LUN. Limit candidate
// reads to the known root disk and the boot firmware disk. Neither LUN
// identity nor an Android slot flag alone authorizes any unverified payload.
static int load() {
    if (!published()) return EAGAIN;
    uint8_t *work = static_cast<uint8_t *>(IOMallocZero(scratchBytes));
    if (!work) return ENOMEM;
    uint64_t slots[2] = {}, last = 0;
    uint8_t lun = 0;
    int rc = capacity(lun, last);
    if (!rc) rc = partitions(lun, last, work, slots);
    if (rc == ENOENT) {
        lun = 4;
        rc = capacity(lun, last);
        if (!rc) rc = partitions(lun, last, work, slots);
    }
    IOFree(work, scratchBytes);
    if (rc) return rc;

    vm_offset_t address = 0;
    if (kmem_alloc(kernel_map, &address, cacheBytes, static_cast<kma_flags_t>(KMA_KOBJECT | KMA_DATA),
                   VM_KERN_MEMORY_SECURITY) != KERN_SUCCESS) return ENOMEM;
    uint8_t *base = reinterpret_cast<uint8_t *>(address);
    // Slot order is irrelevant to byte identity. Never mix files across slots.
    rc = ENOENT;
    for (unsigned i = 0; i < 2; ++i) {
        if (!slots[i]) continue;
        rc = loadSlot(lun, last, slots[i], base);
        if (rc != EACCES) break;
    }
    if (!rc && vm_protect(kernel_map, address, cacheBytes, TRUE, VM_PROT_READ) != KERN_SUCCESS)
        rc = EACCES;
    if (rc) kmem_free(kernel_map, address, cacheBytes);
    else snapshot = base;
    return rc;
}
} // namespace MyronWlanFirmware

extern "C" int myron_wlan_firmware_init(void) {
    using namespace MyronWlanFirmware;
    return snapshot ? 0 : load();
}

extern "C" int myron_wlan_pread(const char *name, uint64_t off, void *buf,
                                 size_t len, uint64_t *size_out) {
    using namespace MyronWlanFirmware;
    if (size_out) *size_out = 0;
    if (!snapshot) return EAGAIN;
    if (!name || !name[0] || (len && !buf)) return EINVAL;
    unsigned start = 0;
    for (const File &file : files) {
        if (!strcmp(name, file.name)) {
            if (off > file.bytes || len > file.bytes - off) return EINVAL;
            if (len) memcpy(buf, snapshot + start + off, len);
            if (size_out) *size_out = file.bytes;
            return 0;
        }
        start += (file.bytes + block - 1) & ~(block - 1u);
    }
    return ENOENT;
}

extern "C" void myron_wlan_firmware_release(void) {
    using namespace MyronWlanFirmware;
    uint8_t *base = snapshot;
    snapshot = nullptr;
    if (base) kmem_free(kernel_map, reinterpret_cast<vm_offset_t>(base), cacheBytes);
}
