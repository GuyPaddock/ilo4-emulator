/* Test adapter. Input: operation, physical fan, millisecond tick, raw PWM.
 * '-' means no dispatched command. F reports a failed write attempt. */
#include <inttypes.h>
#include <stdio.h>
#include "hold_policy.h"

int main(void)
{
    struct fan_policy policy = {0};
    unsigned fan, request;
    uint32_t tick;
    char op;
    int fields;
    while ((fields = scanf(" %c %u %" SCNu32 " %u", &op, &fan, &tick, &request)) == 4) {
        if (op == 'C') {
            puts(configure_hold(&policy, tick) ? "ok" : "invalid");
        } else if (op == 'R') {
            policy = (struct fan_policy){0};
            puts("reset");
        } else if (op == 'S') {
            complete_pwm(&policy, fan, NULL);
            puts("-");
        } else if ((op == 'N' || op == 'E' || op == 'F') && request <= 255) {
            struct fan_history next;
            uint8_t command = select_pwm(&policy, fan, tick, (uint8_t)request,
                                         op != 'E', &next);
            complete_pwm(&policy, fan, op == 'F' ? NULL : &next);
            printf("%u\n", (unsigned)command);
        } else {
            return 2;
        }
    }
    return fields == EOF && !ferror(stdin) ? 0 : 2;
}
