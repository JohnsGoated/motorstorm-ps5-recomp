// PS5 host layer for the MotorStorm port: startup settings, a size-limited log, and thread stacks in direct memory.
#include <errno.h>
#include <stdint.h>
extern "C" int sceKernelGetPhysPageSize(const void*, uint64_t*);
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
#include <ps5platform/shm.h>
#include "ms_prof.h"
extern "C" int ms_game_main(int argc, char** argv);
extern "C" int sceKernelDebugOutText(int, const char*);
extern "C" int sceKernelAvailableFlexibleMemorySize(size_t*);
extern "C" int scePthreadSetaffinity(void*, uint64_t); extern "C" int scePthreadGetaffinity(void*, uint64_t*); extern "C" void* scePthreadSelf(void);
extern "C" void ms_tls_fresh(void); extern "C" void ms_tls_check(int);

// ---- cores. The game's main thread, the sound mixer and the drawing thread each get a core of their own; a core runs two threads at once at about 60%
// speed each, so the first two also keep the other half of theirs empty. Everything else shares the rest. MS_PIN=0 turns it off, MS_PIN=main,mixer,draw,rest
// (hex masks) sets it. The app may use logical cores 0-12.
static uint64_t s_mask[5]; static void* s_role[5]; static bool s_pin;   // 0 the rest, 1 main, 2 mixer, 3 drawing, 4 recorder of graphics calls (MS_MT=1)
static void pin(void* th, uint64_t m, const char* what) { int rc = scePthreadSetaffinity(th, m); uint64_t g = 0; int rg = scePthreadGetaffinity(th, &g); if (rc || what) fprintf(stderr, "[cores] %s: mask %llx, result 0x%08X, now %llx (0x%08X)\n", what ? what : "a thread", (unsigned long long)m, (unsigned)rc, (unsigned long long)g, (unsigned)rg); if (rc && !what) s_pin = false; }
// main and drawing threads are only noted here and moved by watch() later: threads the graphics driver starts from them would inherit the core
// the console keeps the game's launch picture (pic1.dds) over everything until the game says it has something to show
extern "C" int sceSystemServiceHideSplashScreen(void); extern "C" int sceKernelGetCurrentCpu(void);
static int s_hidden;
static void hide_splash(const char* when) { if (__atomic_load_n(&s_hidden, __ATOMIC_ACQUIRE)) return; int rc = sceSystemServiceHideSplashScreen(); if (!rc) __atomic_store_n(&s_hidden, 1, __ATOMIC_RELEASE); fprintf(stderr, "[ps5 host] launch picture hidden (%s): 0x%08X\n", when, (unsigned)rc); }
static void* s_worker[6];      // the SPU job workers, MS_PINW=mask,mask.. (hex) gives each its core
extern "C" void ms_thread_role(int r) { if (r == 3) hide_splash("drawing starts"); if (r >= 16 && r < 22) { s_worker[r - 16] = scePthreadSelf(); return; } if (!s_pin || r < 0 || r > 4) return; void* me = scePthreadSelf(); if (r == 1 || r == 3 || r == 4) s_role[r] = me; else pin(me, s_mask[r], r == 2 ? "sound mixer" : 0); }

// ---- stacks. An app has 448 MB of flexible memory, and pthread stacks come out of it; the toolkit asks for up to
// 256 MB each. The game's big ones come from direct memory instead, capped at MAX_STACK, and are kept for reuse.
static const size_t MAX_STACK = 32u << 20, GUARD = 64u << 10;
struct Stack { void* base; size_t size; double freed; bool busy; };
static Stack s_stacks[512]; static int s_count;
static pthread_mutex_t s_mu = PTHREAD_MUTEX_INITIALIZER;
struct Start { void* (*fn)(void*); void* arg; int slot; };
static long s_started;   // threads started so far
static double now() { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static void leave(void* p) { prof_leave((int)(intptr_t)p); }
static void done(void* p) { int i = (int)(intptr_t)p; if (i < 0) return; pthread_mutex_lock(&s_mu); s_stacks[i].busy = false; s_stacks[i].freed = now(); pthread_mutex_unlock(&s_mu); }
static void* tramp(void* p) { ms_tls_fresh(); if (s_pin) pin(scePthreadSelf(), s_mask[0], 0); Start s = *(Start*)p; free(p); void* r; int pk = prof_enter((void*)s.fn); pthread_cleanup_push(leave, (void*)(intptr_t)pk); pthread_cleanup_push(done, (void*)(intptr_t)s.slot); r = s.fn(s.arg); pthread_cleanup_pop(1); pthread_cleanup_pop(1); return r; }
static int take(size_t size) {
    pthread_mutex_lock(&s_mu); double t = now(); int got = -1;
    // an exiting thread is still on its stack when done() runs, so it is reused only a quarter of a second later
    for (int i = 0; i < s_count; i++) if (!s_stacks[i].busy && s_stacks[i].size == size && t - s_stacks[i].freed > 0.25) { got = i; break; }
    if (got < 0 && s_count < 512) {
        void *base = 0, *view = 0; ps5_shm shm; size_t span = size + GUARD;   // the guard stays reserved and unmapped
        if (!ps5_vrange_reserve(span, (void*)0x3000000000ull, 0x10000, &base)) {
            if (!ps5_shm_create(size, &shm)) {
                if (!ps5_shm_map(&shm, 0, size, (char*)base + GUARD, PS5_SHM_READ | PS5_SHM_WRITE, PS5_SHM_FIXED, &view)) { got = s_count++; s_stacks[got].base = view; s_stacks[got].size = size; }
                else ps5_shm_destroy(&shm);
            }
            if (got < 0) ps5_vrange_release(base, span);
        }
    }
    if (got >= 0) s_stacks[got].busy = true;
    pthread_mutex_unlock(&s_mu); return got;
}
// every other thread (graphics driver, C++ library, this file's own): the link step renames the platform library's version to ps5plat_pthread_create
extern "C" int ps5plat_pthread_create(pthread_t*, const pthread_attr_t*, void* (*)(void*), void*);
static void* tramp_lib(void* p) { ms_tls_fresh(); if (s_pin) pin(scePthreadSelf(), s_mask[0], 0); Start s = *(Start*)p; free(p); return s.fn(s.arg); }
extern "C" int __wrap_pthread_create(pthread_t* th, const pthread_attr_t* attr, void* (*fn)(void*), void* arg) {
    Start* s = (Start*)malloc(sizeof *s); if (!s) return EAGAIN; s->fn = fn; s->arg = arg; s->slot = -1; int r = ps5plat_pthread_create(th, attr, tramp_lib, s); if (r) free(s); return r; }
extern "C" int ms_pthread_create(pthread_t* th, const pthread_attr_t* attr, void* (*fn)(void*), void* arg) {
    size_t want = 0; int det = PTHREAD_CREATE_JOINABLE; __atomic_add_fetch(&s_started, 1, __ATOMIC_RELAXED);
    if (attr) { pthread_attr_getstacksize(attr, &want); pthread_attr_getdetachstate(attr, &det); }
    if (want < (2u << 20)) { Start* s = (Start*)malloc(sizeof *s); if (!s) return pthread_create(th, attr, fn, arg); s->fn = fn; s->arg = arg; s->slot = -1; int r = pthread_create(th, attr, tramp, s); if (r) free(s); return r; }   // the platform library gives these 2 MiB of direct memory
    if (want > MAX_STACK) want = MAX_STACK; want = (want + 0xFFFF) & ~(size_t)0xFFFF;
    int slot = take(want); if (slot < 0) { fprintf(stderr, "[ps5 host] no direct-memory stack of %zu KB\n", want >> 10); return pthread_create(th, attr, fn, arg); }
    Start* s = (Start*)malloc(sizeof *s); if (!s) { done((void*)(intptr_t)slot); return EAGAIN; }
    s->fn = fn; s->arg = arg; s->slot = slot;
    pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstack(&a, s_stacks[slot].base, want); pthread_attr_setdetachstate(&a, det);
    int r = pthread_create(th, &a, tramp, s); pthread_attr_destroy(&a);
    if (r) { free(s); done((void*)(intptr_t)slot); fprintf(stderr, "[ps5 host] pthread_create: %d\n", r); }
    return r;
}
// ---- functions no PS5 module provides
extern "C" FILE* ms_tmpfile() __asm__("tmpfile");   // encrypted save-data files are unpacked into one
extern "C" FILE* ms_tmpfile() { static int n; char p[64]; snprintf(p, sizeof p, "/app0/ms-tmp-%d", __atomic_add_fetch(&n, 1, __ATOMIC_RELAXED)); FILE* f = fopen(p, "w+b"); if (f) unlink(p); return f; }
extern "C" void* ms_sbrk(intptr_t) __asm__("sbrk");
extern "C" void* ms_sbrk(intptr_t) { return (void*)-1; }
extern "C" time_t ms_timegm(struct tm*) __asm__("timegm");
extern "C" time_t ms_timegm(struct tm* t) {          // days from civil date (proleptic Gregorian)
    long y = t->tm_year + 1900L, m = t->tm_mon + 1; y -= m <= 2; long era = (y >= 0 ? y : y - 399) / 400; unsigned yoe = (unsigned)(y - era * 400);
    unsigned doy = (153u * (unsigned)(m + (m > 2 ? -3 : 9)) + 2) / 5 + (unsigned)t->tm_mday - 1, doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return (era * 146097L + (long)doe - 719468L) * 86400L + t->tm_hour * 3600L + t->tm_min * 60L + t->tm_sec; }
extern "C" int ms_isatty(int) { return 0; }
extern "C" long ms_pathconf(const char*, int) { errno = EINVAL; return -1; }
// _setjmp/_longjmp: the callee-saved registers and floating-point control words; no signal mask. 72 bytes of jmp_buf's 96.
__asm__(".text\n.globl _setjmp\n.type _setjmp,@function\n_setjmp:\n mov (%rsp),%rdx\n mov %rdx,(%rdi)\n mov %rbx,8(%rdi)\n mov %rsp,16(%rdi)\n mov %rbp,24(%rdi)\n mov %r12,32(%rdi)\n mov %r13,40(%rdi)\n mov %r14,48(%rdi)\n mov %r15,56(%rdi)\n fnstcw 64(%rdi)\n stmxcsr 68(%rdi)\n xor %eax,%eax\n ret\n.size _setjmp,.-_setjmp\n"
        ".globl _longjmp\n.type _longjmp,@function\n_longjmp:\n mov %esi,%eax\n test %eax,%eax\n jne 1f\n inc %eax\n1: mov (%rdi),%rdx\n mov 8(%rdi),%rbx\n mov 16(%rdi),%rsp\n mov 24(%rdi),%rbp\n mov 32(%rdi),%r12\n mov 40(%rdi),%r13\n mov 48(%rdi),%r14\n mov 56(%rdi),%r15\n fldcw 64(%rdi)\n ldmxcsr 68(%rdi)\n mov %rdx,(%rsp)\n ret\n.size _longjmp,.-_longjmp\n");
// ---- log limit and optional time limit
static const char* LOG = "/app0/ms-log.txt"; static int s_limit;
// every 10 s: how long the console's short sleeps, yields and thread starts really take, and how many threads were started
static void* nothing(void* t) { *(double*)t = now(); return 0; }
static void* probe(void*) {
    for (;;) { double a = 0, am = 0, b = 0, bm = 0, y = 0, c = 0, cm = 0;
        for (int i = 0; i < 20; i++) { timespec d = {0, 1000000}; double t = now(); nanosleep(&d, 0); t = now() - t; a += t; if (t > am) am = t;
            d.tv_nsec = 30000; t = now(); nanosleep(&d, 0); t = now() - t; b += t; if (t > bm) bm = t;
            t = now(); sched_yield(); y += now() - t; }
        for (int i = 0; i < 3; i++) { pthread_t h; double in = 0, t = now(); if (pthread_create(&h, 0, nothing, &in)) { cm = -1; break; } pthread_join(h, 0); t = in - t; c += t; if (t > cm) cm = t; }
        size_t flex = 0; sceKernelAvailableFlexibleMemorySize(&flex);
        fprintf(stderr, "[probe] sleep 1 ms: %.2f ms (max %.2f), sleep 30 us: %.0f us (max %.0f), yield %.1f us, thread start %.0f us (max %.0f), threads started %ld, stacks %d, flexible memory free %zu MB\n",
            a * 50, am * 1e3, b * 5e4, bm * 1e6, y * 5e4, c / 3 * 1e6, cm * 1e6, __atomic_load_n(&s_started, __ATOMIC_RELAXED), s_count, flex >> 20);
        { const uint8_t* g = (const uint8_t*)0x1000000000ull; char o[300]; int w = 0; for (unsigned r = 0; g && r < 16; r++) { int k = 0; for (unsigned i = 0; i < 128; i++) { uint64_t z = 0; if (!sceKernelGetPhysPageSize(g + ((uint64_t)r << 28) + ((uint64_t)i << 21), &z) && z >= 0x200000) k++; } w += snprintf(o + w, sizeof o - w, " %d", k); }
          if (g) fprintf(stderr, "[pages] of the game's memory in 2 MB pages, for each 256 MB (128 is all):%s\n", o); }
        sleep(10); }
    return 0;
}
static void* watch(void*) {
    double t0 = now(); bool cut = false;
    double last = t0, used = 0; int tick = 0;
    for (;;) { sleep(1); fflush(stdout); fflush(stderr); struct stat st; if (tick >= 3 && tick < 30) hide_splash("timer");
        if (s_pin && tick == 20) { if (s_role[1]) pin(s_role[1], s_mask[1], "main thread"); if (s_role[3]) pin(s_role[3], s_mask[3], "drawing thread"); if (s_role[4] && s_mask[4]) pin(s_role[4], s_mask[4], "recorder"); }
        if (tick == 20) if (const char* w = getenv("MS_PINW")) { char* q = (char*)w; for (int i = 0; i < 6 && *q; i++) { uint64_t m = strtoull(q, &q, 16); if (*q == ',') q++; if (m && s_worker[i]) pin(s_worker[i], m, "job worker"); } }
        if (++tick % 10 == 0) { rusage u; if (!getrusage(RUSAGE_SELF, &u)) { double c = u.ru_utime.tv_sec + u.ru_stime.tv_sec + (u.ru_utime.tv_usec + u.ru_stime.tv_usec) * 1e-6, t = now();
            fprintf(stderr, "[ps5 host] cpu use %.2f cores\n", (c - used) / (t - last)); used = c; last = t; } }
        if (!cut && !stat(LOG, &st) && st.st_size > (48 << 20)) { fprintf(stderr, "[ps5 host] log limit reached\n"); freopen("/dev/null", "w", stderr); freopen("/dev/null", "w", stdout); cut = true; }
        if (s_limit && now() - t0 > s_limit) { fprintf(stderr, "[ps5 host] time limit %d s reached, closing\n", s_limit); fflush(stderr); _exit(0); } }
    return 0;
}
// how much a busy neighbour slows core 0 down: about 2x on the other half of the same core, 1x elsewhere
struct Spin { int core; volatile int* go; double t; };
__attribute__((noinline)) static uint64_t burn(long n) { uint64_t a = 3, b = 5, c = 7, d = 9; for (long i = 0; i < n; i++) { a = a * 0x9E3779B97F4A7C15ull + 1; b = b * 0x9E3779B97F4A7C15ull + 1; c = c * 0x9E3779B97F4A7C15ull + 1; d = d * 0x9E3779B97F4A7C15ull + 1; } return a ^ b ^ c ^ d; }
static volatile uint64_t s_sink;
static void* spinner(void* p) { Spin* s = (Spin*)p; scePthreadSetaffinity(scePthreadSelf(), 1ull << s->core); while (!*s->go) s_sink = burn(2000); return 0; }
static void* timer(void* p) { Spin* s = (Spin*)p; scePthreadSetaffinity(scePthreadSelf(), 1); usleep(500); double best = 1; for (int i = 0; i < 4; i++) { double t = now(); s_sink = burn(3000000); t = now() - t; if (t < best) best = t; } s->t = best; return 0; }
static void cores_setup() {
    const char* e = getenv("MS_PIN"); if (e && !strcmp(e, "0")) { fprintf(stderr, "[cores] not assigned\n"); return; }
    for (int c = 0; c < 13; c += 4) { uint64_t was = 0, is = 0; void* me = scePthreadSelf(); int g0 = scePthreadGetaffinity(me, &was), rc = scePthreadSetaffinity(me, 1ull << c); usleep(300); int g1 = scePthreadGetaffinity(me, &is), on = sceKernelGetCurrentCpu(); int back = scePthreadSetaffinity(me, !g0 && was ? was : 0x1FFF);
        fprintf(stderr, "[cores] try core %d: was %llx (0x%08X), set 0x%08X, now %llx (0x%08X), running on %d, back 0x%08X\n", c, (unsigned long long)was, (unsigned)g0, (unsigned)rc, (unsigned long long)is, (unsigned)g1, on, (unsigned)back); }
    double alone = 0; char b[256]; int n = 0, twin = -1; double top = 0, next = 0;
    for (int c = 0; c < 13; c++) { volatile int go = 0; Spin s = {c, &go, 0}, q = {0, &go, 0}; pthread_t a, t; if (c && pthread_create(&a, 0, spinner, &s)) return; if (pthread_create(&t, 0, timer, &q)) { go = 1; if (c) pthread_join(a, 0); return; } pthread_join(t, 0); go = 1; if (c) pthread_join(a, 0);
        if (!c) alone = q.t; else { double x = q.t / alone; n += snprintf(b + n, sizeof b - n, " %d:%.2f", c, x); if (x > top) { next = top; top = x; twin = c; } else if (x > next) next = x; } }
    fprintf(stderr, "[cores] core 0 slowed down by a busy core:%s\n", b);
    unsigned long long m[5] = {0}; if (e && sscanf(e, "%llx,%llx,%llx,%llx,%llx", &m[1], &m[2], &m[3], &m[0], &m[4]) >= 4) for (int i = 0; i < 5; i++) s_mask[i] = m[i];
    else if (twin == 1 && top > 1.15 && next < 1.1) { s_mask[1] = 1; s_mask[2] = 4; s_mask[3] = 0x10; s_mask[0] = 0x1FE0; const char* mt = getenv("MS_MT"); if (mt && *mt == '1') { s_mask[4] = 0x40; s_mask[0] = 0x1FA0; } }
    else { fprintf(stderr, "[cores] not the expected layout, not assigned\n"); return; }
    s_pin = true;
}
static void* game(void*) { ms_thread_role(1); static char a0[] = "motorstorm", a1[] = "/app0/EBOOT.elf"; static char* av[] = {a0, a1, 0}; int r = ms_game_main(2, av); fprintf(stderr, "[ps5 host] game returned %d\n", r); fflush(stderr); exit(r); }
// ---- how much of the console's direct memory is left, and the largest piece of it (the graphics driver's pictures live there)
extern "C" size_t sceKernelGetDirectMemorySize(); extern "C" int sceKernelAvailableDirectMemorySize(int64_t, int64_t, size_t, int64_t*, size_t*);
extern "C" unsigned long long ms_direct_free(unsigned long long* largest) {
    const int64_t end = (int64_t)sceKernelGetDirectMemorySize(); int64_t from = 0; unsigned long long all = 0; *largest = 0; bool any = false;
    for (int k = 0; k < 64 && from < end; k++) { int64_t at = -1; size_t n = 0; if (sceKernelAvailableDirectMemorySize(from, end, 0x10000, &at, &n) || !n) break;
        any = true; all += n; if (n > *largest) *largest = n; if (at < 0) break; from = at + (int64_t)n; }
    if (!any) *largest = all = ~0ull;      // the call told nothing: don't act on it
    return all;
}
// ---- the disc's files are added by the player (setup.py); without them the game would only crash
struct Note { char head[45]; char text[3075]; };
extern "C" int sceKernelSendNotificationRequest(int, Note*, size_t, int);
static void files_check() {
    static const struct { const char* path; long long size; } need[] = {   // size 0: any
        {"/app0/EBOOT.elf", 16044920}, {"/app0/game/PS3_GAME/PARAM.SFO", 0}, {"/app0/game/PS3_GAME/USRDIR/cache_ps3.bin", 232056}, {"/app0/game/PS3_GAME/USRDIR/cache_ps3.cnk", 367016},
        {"/app0/game/PS3_GAME/USRDIR/cache_ps3.dat", 1554430572}, {"/app0/game/PS3_GAME/USRDIR/gui/video/intro1.m2v", 0}, {"/app0/game/PS3_GAME/USRDIR/audio/introenglish.mp3", 0}, {"/app0/dev_flash/sys/external/flashATRAC.pic", 0} };
    for (auto& n : need) { struct stat st; const bool there = !stat(n.path, &st); if (there && (!n.size || st.st_size == n.size)) continue;
        static Note m; snprintf(m.text, sizeof m.text, there ? "MotorStorm: %s isn't complete. Copy it to the PS5 again." : "MotorStorm: %s is missing. Run setup.py on a PC with your own disc image, then copy the folder again.", n.path + 6);
        const int rc = sceKernelSendNotificationRequest(0, &m, sizeof m, 0); fprintf(stderr, "[ps5 host] %s (notice 0x%08X)\n", m.text, rc); fflush(stderr); hide_splash("files missing"); sleep(6); _exit(0); }
}
int main() {
    freopen(LOG, "w", stderr); setvbuf(stderr, 0, _IOLBF, 1 << 16); freopen("/app0/ms-out.txt", "w", stdout); setvbuf(stdout, 0, _IOLBF, 1 << 16);
    fprintf(stderr, "[ps5 host] MotorStorm port starts\n"); sceKernelDebugOutText(0, "[ms-port] starts\n");
    setenv("PS3_VFS_ROOT", "/app0/game", 1); setenv("PS3RECOMP_VK_WINDOW", "1", 1); setenv("PS3RECOMP_VK_GUEST_PROGRAMS", "1", 1); setenv("PS3RECOMP_VK_FPS", "1", 1);
    setenv("PS3_NO_GUEST_PTR_TRAP", "1", 1);   // it reserves the low 4 GB with plain mmap, which an app is refused
    if (FILE* f = fopen("/app0/ms-env.txt", "r")) { char l[256]; while (fgets(l, sizeof l, f)) { l[strcspn(l, "\r\n")] = 0; char* e = strchr(l, '='); if (e && l[0] != '#') { *e = 0; setenv(l, e + 1, 1); } } fclose(f); }
    files_check();
    if (const char* t = getenv("MS_TIME_LIMIT")) s_limit = atoi(t);
    if (const char* pr = getenv("MS_PROFILE")) prof_start(pr, (void*)ms_game_main);
    { const char* t = getenv("MS_TLS"); ms_tls_check(t && !strcmp(t, "0")); }
    cores_setup();
    pthread_t w, g; pthread_create(&w, 0, watch, 0); { pthread_t q; pthread_create(&q, 0, probe, 0); } pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstacksize(&a, 64u << 20);
    if (ms_pthread_create(&g, &a, game, 0)) { fprintf(stderr, "[ps5 host] could not start the game thread\n"); return 1; }
    pthread_join(g, 0); return 0;
}
