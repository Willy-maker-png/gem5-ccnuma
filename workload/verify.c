/* Each SE process uses its CPU ID as its role. */
typedef unsigned long u64;
typedef unsigned int u32;
_Static_assert(sizeof(u64) == 8, "This workload requires RV64/LP64");

#define SHARED_VA       0x40000000UL
#define LINE_BYTES      64UL
#define SAMPLE_COUNT    64UL
#define SAMPLE_STRIDE   128UL  /* Two lines per step keep the same home. */
#define FLAG0_OFFSET    0xF200UL
#define FLAG1_OFFSET    0xF2C0UL
#define WARM_OFFSET     0xE000UL
#define TIMEOUT_CYCLES  2000000UL

static int role;
static int home;
static const char *mode;
static char output[512];
static u64 output_length;

#include "helpers.h"

/* CPU timing includes rdcycle and fence overhead. */
__attribute__((noinline)) static u64 measured_load(const volatile u64 *addr,
                                                 u64 *value)
{
    u64 before, after, data;
    __asm__ volatile(
        "fence rw,rw\n\t"
        "rdcycle %0\n\t"
        "ld %2,0(%3)\n\t"
        "fence rw,rw\n\t"
        "rdcycle %1\n\t"
        : "=&r"(before), "=&r"(after), "=&r"(data)
        : "r"(addr) : "memory");
    *value = data;
    return after - before;
}

static void latency_test(int active_cpu)
{
    volatile u64 *ready = (volatile u64 *)(SHARED_VA + FLAG0_OFFSET);
    if (role != active_cpu) {
        /* Finish logging before signaling the active CPU. */
        prefix("IDLE"); put("\n");
        pass();
        release(ready, 1);
        return;
    }

    wait_at_least(ready, 1);
    u64 settle_start = cycle();
    while (cycle() - settle_start < 4096UL) __asm__ volatile("nop");

    u64 sample[SAMPLE_COUNT];
    u64 data = 0;
    /* Warm up the timing code on a separate line. */
    volatile u64 *warm = (volatile u64 *)(SHARED_VA + WARM_OFFSET);
    for (u64 i = 0; i < 8; ++i) (void)measured_load(warm, &data);

    u64 checksum = 0;
    for (u64 i = 0; i < SAMPLE_COUNT; ++i) {
        volatile u64 *addr = (volatile u64 *)(SHARED_VA +
                            (u64)home * LINE_BYTES + i * SAMPLE_STRIDE);
        sample[i] = measured_load(addr, &data);
        /* Initializing a line would warm it. */
        expect("cold_zero", data, 0);
        if (!sample[i]) fail("cycle_counter", 1, sample[i]);
        checksum += data;
    }

    /* Keep logging outside the timed loop. */
    for (u64 i = 0; i < SAMPLE_COUNT; ++i) {
        prefix("SAMPLE"); put(" index="); number(i);
        put(" offset="); number((u64)home * LINE_BYTES + i * SAMPLE_STRIDE);
        put(" cycles="); number(sample[i]); put("\n");
    }
    prefix("RESULT"); put(" samples="); number(SAMPLE_COUNT);
    put(" checksum="); number(checksum); put("\n");
    pass();
}

static void coherence_test(void)
{
    volatile u64 *x = (volatile u64 *)(SHARED_VA + (u64)home * LINE_BYTES);
    volatile u64 *phase0 = (volatile u64 *)(SHARED_VA + FLAG0_OFFSET);
    volatile u64 *phase1 = (volatile u64 *)(SHARED_VA + FLAG1_OFFSET);
    u64 first, second, last;

    if (role == 0) {
        first = load(x);
        expect("initial_read", first, 0);
        release(phase0, 1);

        /* Wait for both cores to hold a copy of X. */
        wait_at_least(phase1, 1);
        store(x, 42);
        release(phase0, 2);

        /* Recheck 42 before CPU 1 writes. */
        wait_at_least(phase1, 2);
        second = load(x);
        expect("after_peer_read", second, 42);
        release(phase0, 3);

        /* CPU 1 must invalidate our copy before writing 84. */
        wait_at_least(phase1, 3);
        last = load(x);
        expect("after_peer_write", last, 84);
        release(phase0, 4);
    } else {
        wait_at_least(phase0, 1);
        first = load(x);
        expect("initial_read", first, 0);
        release(phase1, 1);

        wait_at_least(phase0, 2);
        second = load(x);
        expect("after_peer_write", second, 42);
        release(phase1, 2);

        wait_at_least(phase0, 3);
        store(x, 84);
        last = load(x);
        expect("own_write", last, 84);
        release(phase1, 3);
        wait_at_least(phase0, 4);
    }

    /* Defer logging to keep the trace clear. */
    observation("initial_read", first);
    observation(role == 0 ? "after_peer_read" : "after_peer_write", second);
    observation(role == 0 ? "after_peer_write" : "own_write", last);
    pass();
}

int main(int argc, char **argv)
{
    if (argc < 4 || argc > 5) {
        put("FAIL usage=verify_latency_or_coherence_ROLE_HOME_ACTIVE_CPU\n");
        return 2;
    }
    mode = argv[1];
    role = bit_arg(argv[2]);
    home = bit_arg(argv[3]);
    if (role < 0 || home < 0) { put("FAIL reason=bad_role_or_home\n"); return 2; }

    if (equal(mode, "latency")) {
        int active_cpu = argc == 5 ? bit_arg(argv[4]) : 0;
        if (active_cpu < 0) { put("FAIL reason=bad_active_cpu\n"); return 2; }
        latency_test(active_cpu);
    } else if (equal(mode, "coherence")) {
        coherence_test();
    } else {
        put("FAIL reason=bad_mode\n");
        return 2;
    }
    return 0;
}
