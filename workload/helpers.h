/* RV64 system calls and synchronization for verify.c. */
static long sys_write(const char *buf, u64 len)
{
    register long a0 __asm__("a0") = 1;
    register const char *a1 __asm__("a1") = buf;
    register u64 a2 __asm__("a2") = len;
    register long a7 __asm__("a7") = 64;
    __asm__ volatile("ecall" : "+r"(a0)
                     : "r"(a1), "r"(a2), "r"(a7) : "memory");
    return a0;
}

__attribute__((noreturn)) static void sys_exit(int status)
{
    register long a0 __asm__("a0") = status;
    register long a7 __asm__("a7") = 93;
    __asm__ volatile("ecall" : : "r"(a0), "r"(a7) : "memory");
    for (;;) __asm__ volatile("nop");
}

static void flush_output(void)
{
    const char *s = output;
    u64 left = output_length;
    while (left) {
        long n = sys_write(s, left);
        if (n <= 0) sys_exit(3);
        s += n;
        left -= (u64)n;
    }
    output_length = 0;
}

static void put(const char *s)
{
    /* Flush on newline or when the buffer fills. */
    while (*s) {
        char ch = *s++;
        output[output_length++] = ch;
        if (ch == '\n' || output_length == sizeof(output)) flush_output();
    }
}

static void number(u64 value)
{
    char buf[24];
    u64 end = sizeof(buf);
    buf[--end] = '\0';
    do {
        buf[--end] = (char)('0' + value % 10UL);
        value /= 10UL;
    } while (value);
    put(buf + end);
}

static int equal(const char *a, const char *b)
{
    while (*a && *a == *b) { ++a; ++b; }
    return *a == *b;
}

static int bit_arg(const char *s)
{
    if (s && (s[0] == '0' || s[0] == '1') && s[1] == '\0')
        return s[0] - '0';
    return -1;
}

static inline void fence(void)
{
    __asm__ volatile("fence rw,rw" : : : "memory");
}

static inline u64 cycle(void)
{
    u64 value;
    __asm__ volatile("rdcycle %0" : "=r"(value) : : "memory");
    return value;
}

static inline u64 load(const volatile u64 *addr)
{
    u64 value;
    __asm__ volatile("ld %0,0(%1)" : "=r"(value) : "r"(addr) : "memory");
    return value;
}

static inline void store(volatile u64 *addr, u64 value)
{
    __asm__ volatile("sd %0,0(%1)" : : "r"(value), "r"(addr) : "memory");
}

static void release(volatile u64 *flag, u64 value)
{
    fence();
    store(flag, value);
}

static void prefix(const char *label)
{
    put(label); put(" mode="); put(mode);
    put(" role="); number((u64)role);
    put(" home="); number((u64)home);
}

__attribute__((noreturn)) static void fail(const char *reason,
                                         u64 expected, u64 observed)
{
    prefix("FAIL"); put(" reason="); put(reason);
    put(" expected="); number(expected);
    put(" observed="); number(observed); put("\n");
    sys_exit(2);
}

static void expect(const char *step, u64 observed, u64 expected)
{
    if (observed != expected) fail(step, expected, observed);
}

/* Pair the fence after polling with the fence in release(). */
static void wait_at_least(volatile u64 *flag, u64 expected)
{
    u64 start = cycle();
    for (;;) {
        u64 seen = load(flag);
        if (seen >= expected) { fence(); return; }
        if (cycle() - start > TIMEOUT_CYCLES)
            fail("sync_timeout", expected, seen);
    }
}

static void observation(const char *step, u64 value)
{
    prefix("OBS"); put(" step="); put(step);
    put(" value="); number(value); put("\n");
}

static void pass(void)
{
    prefix("PASS"); put("\n");
}
