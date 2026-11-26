/* Host differential test of the same freestanding policy compiled for ARM. */
#include <stdio.h>
#include "bounded_hold.c"

static unsigned issue(struct hold_bank *bank, unsigned fan, unsigned demand,
                      unsigned previous, uint32_t elapsed_us)
{
    struct hold_pass pass = {0};
    unsigned offset = 15 + fan;
    struct fan_issue facts = {
        .mode = 1, .history = demand, .group = demand, .duty = demand,
        .prior_register = previous, .register_offset = offset,
        .descriptor = {0x140c0000, offset << 16, 0, 0},
        .resolved_bank = 1, .mapped_bank = 1
    };
    struct elapsed_clock clock = {.low = elapsed_us, .high = 0};
    bounded_hold_begin(bank, fan, &pass);
    unsigned result = bounded_hold_select(&pass, &facts, &clock, fan);
    bounded_hold_finish(bank, &pass);
    return result;
}

int main(void)
{
    const uint32_t elapsed[] = {4999999, 5000000, 5000001};
    unsigned cases = 0;
    unsigned falls_on_rise = 0;
    unsigned largest_fall = 0;
    for (unsigned fan = 4; fan <= 6; ++fan) {
        for (unsigned high = 2; high <= 255; ++high) {
            struct hold_bank seeded = {0};
            struct hold_pass pass = {0};
            if (!bounded_hold_configure(&seeded, &pass, 5000) ||
                issue(&seeded, fan, high, 0, 0) != high)
                return 1;
            for (unsigned low = high > 8 ? high - 8 : 1; low < high; ++low) {
                struct hold_bank pending = seeded;
                if (issue(&pending, fan, low, high, 1000) != high)
                    return 1;
                for (unsigned next = 0; next <= 255; ++next) {
                    for (unsigned i = 0; i < sizeof(elapsed) / sizeof(elapsed[0]); ++i) {
                        struct hold_bank branch = pending;
                        unsigned output = issue(&branch, fan, next, high, 1000 + elapsed[i]);
                        bool still_eligible = next && next < high && high - next <= 8;
                        unsigned expected = still_eligible && elapsed[i] < 5000000 ? high : next;
                        if (output != expected) {
                            fprintf(stderr, "fan %u: %u -> %u -> %u at %u us: got %u expected %u\n",
                                    fan, high, low, next, elapsed[i], output, expected);
                            return 1;
                        }
                        ++cases;
                        if (next > low && output < high) {
                            ++falls_on_rise;
                            if (high - output > largest_fall)
                                largest_fall = high - output;
                        }
                    }
                }
            }
        }
    }
    printf("%u pending-hold cases: %u falls on rising demand, maximum %u counts; every issue covered demand\n",
           cases, falls_on_rise, largest_fall);
    return 0;
}
