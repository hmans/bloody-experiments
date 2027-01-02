// Test-only macOS arm64 probe for Blood 0.0.30. Preserve variadic arguments
// for unrelated commands by tail branching with the original stack intact.
#include <fcntl.h>
#include <stdlib.h>
#include <unistd.h>

_Static_assert(F_FULLFSYNC == 51 && F_BARRIERFSYNC == 85, "unexpected commands");

static int trace;
static unsigned delay;

__attribute__((constructor)) static void setup(void) {
    trace = atoi(getenv("R3_TRACE_FD"));
    delay = atoi(getenv("R3_DELAY_US"));
}

int measured_sync(int fd, int cmd) {
    char kind = cmd == F_FULLFSYNC ? 'F' : 'B';
    if (write(trace, &kind, 1) != 1) _exit(70);
#ifdef JOURNAL_PROBE
    if (journal_probe(fd) < 0) return -1;
#endif
    if (delay) usleep(delay);
    return fcntl(fd, cmd, 0);
}

__attribute__((naked)) static int probe(int fd, int cmd, ...) {
    __asm__("cmp w1, #51\n"
            "b.eq 1f\n"
            "cmp w1, #85\n"
            "b.eq 1f\n"
            "b _fcntl\n1: b _measured_sync");
}

__attribute__((used, section("__DATA,__interpose")))
static const struct { const void *replacement, *original; } hook = {probe, fcntl};
