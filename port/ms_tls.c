/* Per-thread variables without a library call per access. Clang's emulated TLS asks pthread_getspecific every time; here the thread's own pthread_self()
 * value, read straight from its control block, picks a small table entry that holds its array of variables. Where in the block it is gets looked up on
 * the first use by comparing with pthread_self() (run 27 crashed on the console because fs:0 holds nothing there); nothing read from it is ever
 * followed as a pointer. If it is nowhere to be found, each thread's entry comes from a pthread key, as before. */
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { size_t size, align; union { uintptr_t index; void* address; } object; void* value; } Ctl;
typedef struct { void* tp; void** arr; size_t n; pthread_t who; char pad[32]; } Ent;
#define SLOTS 4096u
#define LOOK 32u
static Ent s_tab[SLOTS + LOOK] __attribute__((aligned(64)));
static pthread_mutex_t s_mu = PTHREAD_MUTEX_INITIALIZER; static pthread_once_t s_once = PTHREAD_ONCE_INIT; static pthread_key_t s_key; static uintptr_t s_count;
static int s_lib; static pthread_key_t s_libkey;   /* 1: pthread_self() isn't in the control block, each thread's entry comes from a pthread key */
static uintptr_t s_off = 0x10;
static inline void* at(uintptr_t o) { void* p; __asm__("movq %%fs:(%1),%0" : "=r"(p) : "r"(o)); return p; }
static inline void* self(void) { return at(s_off); }
static inline Ent* home(void* tp) { const uintptr_t v = (uintptr_t)tp; return &s_tab[(v >> 4 ^ v >> 12 ^ v >> 20) & (SLOTS - 1u)]; }
static void drop(Ent* e) { void** a = e->arr; const size_t n = e->n; e->arr = 0; e->n = 0; for (size_t i = 0; i < n; i++) if (a[i]) free(((void**)a[i])[-1]); free(a); if (!s_lib) __atomic_store_n(&e->tp, (void*)1, __ATOMIC_RELEASE); }
static Ent* find(void* tp) { if (s_lib) return (Ent*)pthread_getspecific(s_libkey); Ent* e = home(tp); for (unsigned i = 0; i < LOOK; i++) if (e[i].tp == tp) return e + i; return 0; }
/* other libraries' thread-exit code may still use variables: go in the last round (the system makes four) */
static void leave(void* v) { const uintptr_t k = (uintptr_t)v; if (k < 4u) { pthread_setspecific(s_key, (void*)(k + 1u)); return; } Ent* e = find(self()); if (e) drop(e); }
static void once(void) {
    if (pthread_key_create(&s_key, leave) || pthread_key_create(&s_libkey, 0)) abort();
    static const uintptr_t o[3] = { 0x10, 0, 8 }; void* const me = (void*)pthread_self(); for (int i = 0; i < 3; i++) if (me && at(o[i]) == me) { s_off = o[i]; return; }
    s_lib = 1;
}
/* first thing in a new thread: nothing may be left of an earlier thread at the same address */
void ms_tls_fresh(void) { pthread_once(&s_once, once); Ent* e = find(self()); if (e) drop(e); }
__attribute__((noinline, cold)) static void* slow(Ctl* c) {
    pthread_once(&s_once, once); void* const tp = s_lib ? (void*)pthread_self() : self();
    uintptr_t ix = __atomic_load_n(&c->object.index, __ATOMIC_ACQUIRE);
    if (!ix) { pthread_mutex_lock(&s_mu); ix = c->object.index; if (!ix) { ix = ++s_count; __atomic_store_n(&c->object.index, ix, __ATOMIC_RELEASE); } pthread_mutex_unlock(&s_mu); }
    Ent* e = find(tp);
    if (!e) {
        if (s_lib) { e = (Ent*)calloc(1, sizeof *e); if (!e) abort(); pthread_setspecific(s_libkey, e); }
        Ent* h = home(tp);
        for (unsigned i = 0; i < LOOK && !e; i++) for (void* was = __atomic_load_n(&h[i].tp, __ATOMIC_ACQUIRE); (uintptr_t)was <= 1u; ) if (__atomic_compare_exchange_n(&h[i].tp, &was, tp, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) { e = h + i; break; }
        if (!e) { fprintf(stderr, "[tls] no place for a thread\n"); abort(); }
        e->arr = 0; e->n = 0; e->who = pthread_self(); pthread_setspecific(s_key, (void*)1);
    } else if (!pthread_equal(e->who, pthread_self())) {   /* left over from a finished thread */
        static int said; if (__atomic_fetch_add(&said, 1, __ATOMIC_RELAXED) < 8) fprintf(stderr, "[tls] leftovers of thread %p in thread %p at %p\n", (void*)e->who, (void*)pthread_self(), tp);
        drop(e); __atomic_store_n(&e->tp, tp, __ATOMIC_RELEASE); e->who = pthread_self(); pthread_setspecific(s_key, (void*)1);
    }
    if (ix > e->n) { const size_t n = (ix + 63u) & ~(size_t)63u; void** a = (void**)realloc(e->arr, n * sizeof *a); if (!a) abort(); memset(a + e->n, 0, (n - e->n) * sizeof *a); e->arr = a; e->n = n; }
    if (!e->arr[ix - 1u]) {
        size_t al = c->align < sizeof(void*) ? sizeof(void*) : c->align; char* raw = (char*)malloc(c->size + al + sizeof(void*)); if (!raw) abort();
        void** p = (void**)(((uintptr_t)raw + sizeof(void*) + al - 1u) & ~(uintptr_t)(al - 1u)); p[-1] = raw;
        if (c->value) memcpy(p, c->value, c->size); else memset(p, 0, c->size); e->arr[ix - 1u] = p;
    }
    return e->arr[ix - 1u];
}
/* for the log, and a last look that it holds in other threads too; force: always the library's way */
typedef struct { void *v[3], *me; } Chk;
static void* chk(void* p) { Chk* c = (Chk*)p; c->v[0] = at(0); c->v[1] = at(8); c->v[2] = at(0x10); c->me = (void*)pthread_self(); return 0; }
void ms_tls_check(int force) {
    pthread_once(&s_once, once); Chk c[3]; memset(c, 0, sizeof c); chk(&c[0]); int ok = !force && !s_lib;
    for (int i = 1; i < 3; i++) { pthread_t t; if (!pthread_create(&t, 0, chk, &c[i])) pthread_join(t, 0); else ok = 0; }
    for (int i = 0; i < 3; i++) { fprintf(stderr, "[tls] thread %p: %p %p %p\n", c[i].me, c[i].v[0], c[i].v[1], c[i].v[2]); if (c[i].v[s_off == 0x10 ? 2 : s_off == 8 ? 1 : 0] != c[i].me) ok = 0; }
    if (!ok) s_lib = 1;
    if (s_lib) fprintf(stderr, "[tls] through the library\n"); else fprintf(stderr, "[tls] direct, at %#lx\n", (unsigned long)s_off);
}
void* __emutls_get_address(Ctl* c) {
    if (__builtin_expect(s_lib, 0)) { Ent* l = (Ent*)pthread_getspecific(s_libkey); const uintptr_t i = c->object.index; return l && i - 1u < l->n && l->arr[i - 1u] ? l->arr[i - 1u] : slow(c); }
    void* const tp = self(); Ent* const e = home(tp); const uintptr_t ix = c->object.index;
    if (__builtin_expect(e->tp == tp && ix - 1u < e->n, 1)) { void* p = e->arr[ix - 1u]; if (__builtin_expect(p != 0, 1)) return p; }
    Ent* const f = e + 1;
    if (f->tp == tp && ix - 1u < f->n) { void* p = f->arr[ix - 1u]; if (p) return p; }
    return slow(c);
}
