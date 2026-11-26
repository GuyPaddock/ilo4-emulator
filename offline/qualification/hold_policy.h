/* Offline policy only. Calls for a controller must be serialized, including
 * prepare, native dispatch, and completion. No hardware or iLO ABI here. */
#ifndef HOLD_POLICY_H
#define HOLD_POLICY_H

#include <stdbool.h>
#include <stdint.h>

struct fan_history {
    uint32_t pending_since_ms;
    uint8_t emitted, previous_request, pending;
    bool valid, has_pending;
};

struct fan_policy {
    struct fan_history channel[3]; /* physical fans 4, 5, 6 */
    uint32_t duration_ms;
};

/* The caller must verify administrative privilege before invoking this
 * in-memory setting. A zero-initialized instance starts disabled. */
static inline bool configure_hold(struct fan_policy *policy, uint32_t ms)
{
    if (ms > 5000)
        return false;
    if (policy->duration_ms != ms)
        *policy = (struct fan_policy){ .duration_ms = ms };
    return true;
}

/* Prepare a logical PWM without claiming a write has happened. On skipped
 * dispatch, leave the native skip intact. Never send an extra write. */
static inline uint8_t select_pwm(const struct fan_policy *policy, unsigned fan,
                                 uint32_t now, uint8_t request, bool ordinary,
                                 struct fan_history *next)
{
    *next = (struct fan_history){0};
    if (fan < 4 || fan > 6 || !ordinary || policy->duration_ms == 0)
        return request;

    *next = policy->channel[fan - 4];
    if (!next->valid || request >= next->emitted) {
        next->emitted = request;
        next->has_pending = false;
    } else if (!next->has_pending || request > next->previous_request) {
        next->pending = request;
        next->has_pending = true;
        next->pending_since_ms = now;
    } else if ((uint32_t)(now - next->pending_since_ms) >= policy->duration_ms) {
        next->emitted = next->pending;
        next->has_pending = request < next->emitted;
        next->pending = request;
        next->pending_since_ms = now;
    }
    next->valid = true;
    next->previous_request = request;
    return next->emitted;
}

/* Use NULL for failure, skip, manual handover or channel invalidation.
 * A successful exceptional selection already has invalid history. */
static inline void complete_pwm(struct fan_policy *policy, unsigned fan,
                                const struct fan_history *accepted)
{
    if (fan >= 4 && fan <= 6)
        policy->channel[fan - 4] = accepted ? *accepted : (struct fan_history){0};
}

#endif
