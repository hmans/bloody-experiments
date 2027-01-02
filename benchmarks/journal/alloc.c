//go:build ignore

// Untimed process totals for the Darwin native executables. Count realloc
// as one release and one request. No logging or heap allocation on hot paths.
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <malloc/malloc.h>

static _Atomic size_t allocations, requested, releases, released;

static void request(size_t n) {
    allocations++;
    requested += n;
}

static void release(void *p) {
    if (p) {
        releases++;
        released += malloc_size(p);
    }
}

static void *observe_malloc(size_t n) {
    request(n);
    return malloc(n);
}

static void *observe_calloc(size_t count, size_t size) {
    request(count * size);
    return calloc(count, size);
}

static void *observe_realloc(void *ptr, size_t n) {
    release(ptr);
    request(n);
    return realloc(ptr, n);
}

static void observe_free(void *ptr) {
    release(ptr);
    free(ptr);
}

__attribute__((destructor))
static void totals(void) {
    fprintf(stderr, "alloc %zu %zu %zu %zu 0\n", atomic_load(&allocations),
            atomic_load(&requested), atomic_load(&releases), atomic_load(&released));
}

__attribute__((used, section("__DATA,__interpose")))
static const struct { const void *replacement, *original; } calls[] = {
    {observe_malloc, malloc}, {observe_calloc, calloc},
    {observe_realloc, realloc}, {observe_free, free}
};
