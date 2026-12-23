/* Guest arena on the PS5: direct memory, because an installed app has only 448 MB of flexible memory and an
 * anonymous 4 GB mmap is refused there (ENOMEM, measured 2026-12-19). 4 GB aligned, zeroed, read/write. */
#ifndef PS3RECOMP_PS5_GUEST_ARENA_H
#define PS3RECOMP_PS5_GUEST_ARENA_H
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <ps5platform/shm.h>
#define PS5_ARENA_HINT  ((uintptr_t)0x1000000000ull)
#define PS5_ARENA_ALIGN ((size_t)0x100000000ull)
static inline uint8_t* ps5_guest_arena_map(uint64_t size)
{
    const size_t bytes = ((size_t)size + 0xFFFFu) & ~(size_t)0xFFFFu;
    struct ps5_shm shm; void* base = NULL; void* view = NULL;
    int r = -1;
    /* The kernel refuses a 4 GB alignment argument (0x80020016), so each 4 GB aligned address is asked for with the
     * ordinary 64 KB one, and a range it moved elsewhere is given back. */
    for (int i = 0; i < 16 && !base; i++) {
        void* at = NULL;
        r = ps5_vrange_reserve(bytes, (void*)(PS5_ARENA_HINT + (uintptr_t)i * PS5_ARENA_ALIGN), 0x10000, &at);
        if (r) { fprintf(stderr, "[ps5 arena] reserve %d: 0x%08x\n", i, (unsigned)r); continue; }
        if ((uintptr_t)at & (PS5_ARENA_ALIGN - 1u)) { fprintf(stderr, "[ps5 arena] reserve %d landed at %p\n", i, at); ps5_vrange_release(at, bytes); continue; }
        base = at;
    }
    if (!base) return NULL;
    r = ps5_shm_create(bytes, &shm);
    if (r) { fprintf(stderr, "[ps5 arena] allocate: 0x%08x\n", (unsigned)r); ps5_vrange_release(base, bytes); return NULL; }
    r = ps5_shm_map(&shm, 0, bytes, base, PS5_SHM_READ | PS5_SHM_WRITE, PS5_SHM_FIXED, &view);
    if (r) {
        fprintf(stderr, "[ps5 arena] map: 0x%08x\n", (unsigned)r);
        ps5_shm_destroy(&shm); ps5_vrange_release(base, bytes); return NULL;
    }
    fprintf(stderr, "[ps5 arena] %zu MB at %p\n", bytes >> 20, view);
    memset(view, 0, bytes);   /* direct memory is not promised to arrive zeroed */
    return (uint8_t*)view;    /* held until the app exits */
}
#endif
