//go:build ignore

// Reuse the arm64 variadic trampoline and trace full vs barrier sync.
#define JOURNAL_PROBE
static int journal_probe(int fd);
#include "../../tests/sync_probe.c"
#include <errno.h>

static int journal_fd = -1;

static int journal_probe(int fd) {
    if (fd != journal_fd) _exit(71);
    if (getenv("R3_FAIL_SYNC")) {
        errno = EIO;
        return -1;
    }
    return 0;
}

static void mark(char c) {
    if (write(trace, &c, 1) != 1) _exit(70);
}

static ssize_t observe_write(int fd, const void *buf, size_t size, off_t off) {
    journal_fd = fd;
    mark('W');
    static unsigned calls;
    if (getenv("FAIL_SECOND_WRITE") && ++calls == 2) {
        errno = EIO;
        return -1;
    }
    if (getenv("SHORT_WRITE") && size > 32) size = 32;
    return pwrite(fd, buf, size, off);
}

static int observe_close(int fd) {
    if (fd == journal_fd) {
        mark('C');
        journal_fd = -1;
    }
    return close(fd);
}

static int observe_sync(int fd) {
    mark('S');
    return fsync(fd);
}

__attribute__((used, section("__DATA,__interpose")))
static const struct { const void *replacement, *original; } calls[] = {
    {observe_write, pwrite}, {observe_close, close}, {observe_sync, fsync}
};
