// Sampling profiler: every 5 ms, asks each thread that has used processor time since the last look where it is.
// Records (32 bytes) go to a file; ms_profread.py turns them into names. Started by MS_PROFILE=<file>.
#include <atomic>
#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>
struct ProfRec { uint32_t ms; uint16_t thread, kind; int32_t at[6]; };   // kind 0 sample, 1 cpu microseconds in the last second, 2 thread started (at = its function), 3 where a sleeping thread is (every 10 s)
struct ProfThread { pthread_t t; void* fn; uint16_t id; bool live; clockid_t clock; bool has_clock; int64_t seen, sec; };
static ProfThread s_pt[512]; static int s_ptn; static uint16_t s_ptid; static pthread_mutex_t s_pmu = PTHREAD_MUTEX_INITIALIZER;
static FILE* s_pf; static char* s_pref; static double s_pt0;
static std::atomic<int> s_pstate, s_pwords{48}; static int32_t s_pat[6];
// MS_PROFILE_DEEP=<file>:<thread,thread..>:<from s>:<to s>:<every us>   only these threads (8 at most), 63 places from its stack each time (256-byte records: microseconds, places)
static int32_t s_deep[63]; static std::atomic<bool> s_pdeep; static FILE* s_df; static int s_dthread[8], s_dn, s_dus; static double s_dfrom, s_dto;
static double prof_now() { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static int64_t prof_cpu(const ProfThread& p) { timespec t; return p.has_clock && !clock_gettime(p.clock, &t) ? t.tv_sec * 1000000000ll + t.tv_nsec : -1; }
static int32_t prof_rel(uint64_t a) { int64_t d = (int64_t)a - (int64_t)(uintptr_t)s_pref; return d > -(256ll << 20) && d < (256ll << 20) ? (int32_t)d : INT32_MIN; }
static void prof_signal(int, siginfo_t*, void* u) {
    const int e = errno; int want = 1;
    if (s_pstate.compare_exchange_strong(want, 2)) {
        const ucontext_t* uc = (const ucontext_t*)u;
#ifdef __linux__
        const uint64_t ip = (uint64_t)uc->uc_mcontext.gregs[REG_RIP], sp = (uint64_t)uc->uc_mcontext.gregs[REG_RSP];
#else
        const uint64_t ip = (uint64_t)uc->uc_mcontext.mc_rip, sp = (uint64_t)uc->uc_mcontext.mc_rsp;
#endif
        for (int i = 0; i < 6; i++) s_pat[i] = INT32_MIN;
        if (s_pdeep.load()) { for (int i = 0; i < 63; i++) s_deep[i] = INT32_MIN; s_deep[0] = prof_rel(ip); int n = 1;
            if (!(sp & 7)) for (int i = 0; i < s_pwords.load(std::memory_order_relaxed) && n < 63; i++) { const int32_t r = prof_rel(((const uint64_t*)sp)[i]); if (r != INT32_MIN) s_deep[n++] = r; }
            s_pstate.store(3); errno = e; return; }
        s_pat[0] = prof_rel(ip); int n = 1;
        if (!(sp & 7)) for (int i = 0; i < s_pwords.load(std::memory_order_relaxed) && n < 6; i++) { const int32_t r = prof_rel(((const uint64_t*)sp)[i]); if (r != INT32_MIN) s_pat[n++] = r; }
        s_pstate.store(3);
    }
    errno = e;
}
static void prof_put(uint16_t id, uint16_t kind, const int32_t* at) { ProfRec r; r.ms = (uint32_t)((prof_now() - s_pt0) * 1000); r.thread = id; r.kind = kind; memcpy(r.at, at, sizeof r.at); fwrite(&r, sizeof r, 1, s_pf); }
static int prof_enter(void* fn) {     // on the new thread
    if (!s_pf) return -1;
    pthread_mutex_lock(&s_pmu); int k = -1; for (int i = 0; i < s_ptn; i++) if (!s_pt[i].live) { k = i; break; }
    if (k < 0 && s_ptn < 512) k = s_ptn++;
    if (k >= 0) { ProfThread& p = s_pt[k]; p = ProfThread(); p.t = pthread_self(); p.fn = fn; p.id = ++s_ptid; p.live = true; p.has_clock = !pthread_getcpuclockid(p.t, &p.clock); p.seen = p.sec = prof_cpu(p);
        int32_t a[6] = { prof_rel((uint64_t)(uintptr_t)fn), p.has_clock && p.seen >= 0, 0, 0, 0, 0 }; prof_put(p.id, 2, a); }
    pthread_mutex_unlock(&s_pmu); return k;
}
static void prof_leave(int k) { if (k < 0) return; pthread_mutex_lock(&s_pmu); s_pt[k].live = false; pthread_mutex_unlock(&s_pmu); }
static void prof_deep() {      // the sampler's thread, while the window lasts; the thread's number in the list goes into the top 4 bits of the time
    pthread_t t[8]; int m = 0; ProfThread* pt[8]; int64_t was[8] = {0}; for (int k = 0; k < s_dn; k++) { bool f = false; for (int i = 0; i < s_ptn; i++) if (s_pt[i].live && s_pt[i].id == s_dthread[k]) { t[k] = s_pt[i].t; pt[k] = &s_pt[i]; f = true; } if (!f) s_dthread[k] = 0; else m++; }
    if (!m) return;
    s_pdeep.store(true); long n = 0; double next = prof_now();
    while (prof_now() - s_pt0 < s_dto) {
        next += s_dus * 1e-6; const double w = next - prof_now(); if (w > 0) usleep((useconds_t)(w * 1e6)); else next = prof_now();
        for (int k = 0; k < s_dn; k++) { if (!s_dthread[k]) continue;
            if (s_dthread[k] != 1) { const int64_t c = prof_cpu(*pt[k]), d = c - was[k]; was[k] = c; if (d < 60000) { const uint32_t us = (uint32_t)((prof_now() - s_pt0) * 1e6) | (uint32_t)k << 28; int32_t z[63]; for (int i = 0; i < 63; i++) z[i] = INT32_MIN; z[1] = (int32_t)d; fwrite(&us, 4, 1, s_df); fwrite(z, 4, 63, s_df); continue; } }   // asleep: a signal would end its wait
            s_pwords.store(s_dthread[k] == 1 ? 1200 : 60);      // the others may be close to the end of a small stack
            s_pstate.store(1); const uint32_t us = (uint32_t)((prof_now() - s_pt0) * 1e6) | (uint32_t)k << 28; if (pthread_kill(t[k], SIGPROF)) { s_pstate.store(0); continue; }
            const double a = prof_now(); while (s_pstate.load() != 3 && prof_now() - a < 0.01) sched_yield();
            int one = 1; if (s_pstate.load() != 3) { if (s_pstate.compare_exchange_strong(one, 0)) continue; while (s_pstate.load() != 3) sched_yield(); }
            fwrite(&us, 4, 1, s_df); fwrite(s_deep, 4, 63, s_df); n++; s_pstate.store(0); } }
    s_pdeep.store(false); fclose(s_df); s_df = 0; fprintf(stderr, "[profile] deep: %ld samples\n", n);
}
static void* prof_main(void*) {
    int tick = 0; long wrote = 0, lost = 0;
    for (;;) {
        usleep(5000); ++tick; static int f1, f2, f0, fn = -1; if (fn < 0) { const char* e = getenv("MS_PROFILE_FAST"); fn = e && sscanf(e, "%d,%d:%d:%d", &f1, &f2, &f0, &fn) == 4 ? fn : 0; }   // MS_PROFILE_FAST=<thread>,<thread>:<from s>:<to s>   only these two, every 5 ms
        const double at = prof_now() - s_pt0; const bool fast = fn && at > f0 && at < fn; if (!fast && tick > 12000 && tick % 8) continue;   // after the first minute every 40 ms, so the file covers the whole run
        static double s_sweep; const bool sweep = prof_now() - s_sweep > 10; if (sweep) s_sweep = prof_now();
        if (s_df && prof_now() - s_pt0 > s_dfrom) prof_deep();
        pthread_mutex_lock(&s_pmu);
        for (int i = 0; i < s_ptn; i++) { ProfThread& p = s_pt[i]; if (!p.live || (fast && p.id != f1 && p.id != f2)) continue;
            const int64_t c = prof_cpu(p);
            if (tick % 200 == 0 && c >= 0) { int32_t a[6] = { (int32_t)((c - p.sec) / 1000), 0, 0, 0, 0, 0 }; p.sec = c; if (a[0] > 500) prof_put(p.id, 1, a); }
            const bool idle = c >= 0 && c - p.seen < 400000;      // asleep or nearly: leave its system call alone
            if (!fast && idle && !sweep) continue;
            if (!fast && c < 0 && tick % 4) continue;
            s_pwords.store(idle || c < 0 ? 160 : 48, std::memory_order_relaxed);
            p.seen = c; s_pstate.store(1);
            if (pthread_kill(p.t, SIGPROF)) { s_pstate.store(0); continue; }
            const double t = prof_now(); while (s_pstate.load() != 3 && prof_now() - t < 0.002) sched_yield();
            int one = 1; if (s_pstate.load() == 3) { prof_put(p.id, idle ? 3 : 0, s_pat); wrote++; } else if (s_pstate.compare_exchange_strong(one, 0)) lost++; else { while (s_pstate.load() != 3) sched_yield(); lost++; }
            s_pstate.store(0); }
        if (tick % 200 == 0) fflush(s_pf);
        pthread_mutex_unlock(&s_pmu);
        if (wrote > 1500000) { fprintf(stderr, "[profile] full, %ld samples, %ld missed\n", wrote, lost); return 0; }
        if (tick % 6000 == 0) fprintf(stderr, "[profile] %ld samples, %ld missed\n", wrote, lost);
    }
}
static void prof_start(const char* path, void* ref) {
    s_pref = (char*)ref; s_pt0 = prof_now(); s_pf = fopen(path, "wb"); if (!s_pf) { fprintf(stderr, "[profile] cannot write %s\n", path); return; }
    if (const char* d = getenv("MS_PROFILE_DEEP")) { char f[200], l[100]; if (sscanf(d, "%199[^:]:%99[^:]:%lf:%lf:%d", f, l, &s_dfrom, &s_dto, &s_dus) == 5 && (s_df = fopen(f, "wb"))) { for (char* q = strtok(l, ","); q && s_dn < 8; q = strtok(0, ",")) s_dthread[s_dn++] = atoi(q); }
        if (s_df) setvbuf(s_df, 0, _IOFBF, 1 << 20); }
    setvbuf(s_pf, 0, _IOFBF, 1 << 18); struct sigaction sa; memset(&sa, 0, sizeof sa); sa.sa_sigaction = prof_signal; sa.sa_flags = SA_SIGINFO | SA_RESTART; sigemptyset(&sa.sa_mask);
    if (sigaction(SIGPROF, &sa, 0)) { fprintf(stderr, "[profile] no signal handler: %d\n", errno); fclose(s_pf); s_pf = 0; return; }
    pthread_t t; if (pthread_create(&t, 0, prof_main, 0)) { fclose(s_pf); s_pf = 0; return; } fprintf(stderr, "[profile] on, writing %s\n", path);
}
