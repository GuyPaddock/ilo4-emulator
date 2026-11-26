/* Host-emulator fixture. Arguments point into ordinary test RAM. */
#include "hold_policy.h"

struct event {
    uint32_t op, fan, tick, request;
};

/* Encode non-PWM results above 255. The input array is never modified. */
void run_events(const struct event *events, uint32_t *outputs, unsigned count)
{
    struct fan_policy policy = {0};
    for (unsigned i = 0; i < count; ++i) {
        const struct event *event = &events[i];
        switch (event->op) {
        case 'R':
            policy = (struct fan_policy){0};
            outputs[i] = 256;
            break;
        case 'C':
            outputs[i] = configure_hold(&policy, event->tick) ? 257 : 258;
            break;
        case 'S':
            complete_pwm(&policy, event->fan, 0);
            outputs[i] = 259;
            break;
        case 'N':
        case 'E':
        case 'F': {
            struct fan_history next;
            outputs[i] = select_pwm(&policy, event->fan, event->tick, event->request,
                                    event->op != 'E', &next);
            complete_pwm(&policy, event->fan, event->op == 'F' ? 0 : &next);
            break;
        }
        default:
            outputs[i] = 260;
            break;
        }
    }
}
