/* Offline native-output candidate. One fan worker owns this bank. */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum { FIRST_FAN = 4, LAST_FAN = 6, MAX_EXTRA_COUNTS = 8, MAX_HELD_ISSUES = 5 };

struct channel_hold {
    uint64_t last_us, start_us;
    uint8_t issued, held_issues;
    bool seeded;
    uint32_t record_id, register_bank;
};

struct hold_bank {
    struct channel_hold channels[LAST_FAN - FIRST_FAN + 1];
    uint32_t duration_ms;
};

struct hold_pass {
    struct channel_hold *channel;
    uint32_t duration_ms;
    unsigned fan;
    bool can_publish;
    bool was_seeded;
};

/* Scalar facts from the native worker. Mode, duty and history retain their
 * original units. The four little-endian descriptor words come from the current physical record. */
struct fan_issue {
    uint32_t mode, history;
    uint8_t group, duty, ceiling;
    uint8_t prior_register;
    uint32_t register_offset;
    uint32_t descriptor[4];
    uint32_t resolved_bank, mapped_bank;
};

struct elapsed_clock {
    volatile const uint32_t low, high;
};

/* The offline ARM fixture encodes this read-only argument in little endian. */
_Static_assert(sizeof(struct fan_issue) == 40 && offsetof(struct fan_issue, history) == 4 &&
               offsetof(struct fan_issue, group) == 8 && offsetof(struct fan_issue, duty) == 9 &&
               offsetof(struct fan_issue, ceiling) == 10 && offsetof(struct fan_issue, prior_register) == 11 &&
               offsetof(struct fan_issue, register_offset) == 12 && offsetof(struct fan_issue, descriptor) == 16 &&
               offsetof(struct fan_issue, resolved_bank) == 32 && offsetof(struct fan_issue, mapped_bank) == 36,
               "unexpected fan issue ABI");

/* HEALTH object 11 in the pinned stock boot table. The ceiling at +0x61
 * is the last byte the adapter reads. Check the span before any load. */
bool bounded_hold_can_sample_record(uint32_t record, uint32_t descriptor,
                                    uint32_t resolved_bank, uint32_t mapped_bank)
{
    const uint32_t base = 0x18f000;
    const uint32_t length = 0x30000;
    return resolved_bank != 0 && resolved_bank == mapped_bank &&
           record >= base && record - base <= length - 0x62 &&
           descriptor == record + 0x30;
}

/* Experimental register-sampled route. This storage belongs to one pass.
 * Source is an identity only. No operation dereferences a native record. */
enum sample_kind { SAMPLE_GROUP, SAMPLE_CEILING_ADDRESS, SAMPLE_CEILING,
                   SAMPLE_CLASS, SAMPLE_BANK_TYPE, SAMPLE_FLAGS, SAMPLE_COUNT };

struct sample_pass {
    uint32_t source;
    uint8_t seen, group;
    bool rejected;
};

size_t bounded_hold_sample_size(void)
{
    return sizeof(struct sample_pass);
}

void bounded_hold_reset_samples(struct sample_pass *pass)
{
    *pass = (struct sample_pass){0};
}

void bounded_hold_capture(struct sample_pass *pass, unsigned kind, uint32_t source, uint32_t value)
{
    if (kind >= SAMPLE_COUNT || pass->seen != (1U << kind) - 1) {
        pass->rejected = true;
        return;
    }
    pass->seen |= 1U << kind;
    if (kind != SAMPLE_CEILING) {
        if (!source || (pass->source && pass->source != source))
            pass->rejected = true;
        pass->source = source;
    }
    if (kind == SAMPLE_GROUP) {
        pass->group = (uint8_t)value;
        pass->rejected |= value > 255;
    } else if (kind != SAMPLE_CEILING_ADDRESS) {
        uint32_t expected = 0;
        if (kind == SAMPLE_CLASS)
            expected = 12;
        if (kind == SAMPLE_BANK_TYPE)
            expected = 20;
        pass->rejected |= value != expected;
    }
}

/* A valid group can be zero. Reserve 256 for incomplete or ineligible input. */
unsigned bounded_hold_sampled_group(const struct sample_pass *pass, uint32_t source)
{
    return !pass->rejected && pass->source == source && pass->seen == (1U << SAMPLE_COUNT) - 1
        ? pass->group : 256;
}

/* A new owner may receive memory containing an interrupted predecessor's state. */
static __attribute__((noinline)) void initialize_worker(struct hold_bank *bank, struct hold_pass *pass,
                             struct sample_pass *samples)
{
    *bank = (struct hold_bank){0};
    *pass = (struct hold_pass){0};
    *samples = (struct sample_pass){0};
}

void bounded_hold_initialize(struct hold_bank *bank, struct hold_pass *pass, struct sample_pass *samples)
{
    initialize_worker(bank, pass, samples);
}

size_t bounded_hold_size(void)
{
    return sizeof(struct hold_bank);
}

size_t bounded_hold_pass_size(void)
{
    return sizeof(struct hold_pass);
}

/* Applied by the sole owner at a pass boundary. Task entry initializes the bank separately. */
bool bounded_hold_configure(struct hold_bank *bank, struct hold_pass *pass, uint32_t duration_ms)
{
    if (duration_ms > 5000)
        return false;
    if (bank->duration_ms != duration_ms) {
        *bank = (struct hold_bank){ .duration_ms = duration_ms };
        *pass = (struct hold_pass){0};
    }
    return true;
}

/* Called by the owner on a native history clear or nonautomatic iteration. */
void bounded_hold_invalidate(struct hold_bank *bank, struct hold_pass *pass)
{
    if (bank->duration_ms) {
        for (unsigned i = 0; i < LAST_FAN - FIRST_FAN + 1; ++i)
            bank->channels[i].seeded = false;
        pass->duration_ms = 0;
        pass->can_publish = false;
    }
}

/* Run at the start of every channel pass, before any skip or failed dispatch.
 * Detach history: an abandoned pass cannot publish an unissued command. */
bool bounded_hold_begin(struct hold_bank *bank, unsigned fan, struct hold_pass *pass)
{
    pass->can_publish = false;
    pass->duration_ms = bank->duration_ms;
    if (!bank->duration_ms || fan < FIRST_FAN || fan > LAST_FAN) {
        pass->duration_ms = 0;
        pass->channel = NULL;
        return false;
    }
    struct channel_hold *channel = &bank->channels[fan - FIRST_FAN];
    pass->fan = fan;
    pass->channel = channel;
    pass->was_seeded = channel->seeded;
    channel->seeded = false;
    return true;
}

bool bounded_hold_begin_sampled(struct hold_bank *bank, unsigned fan, struct hold_pass *pass,
                                struct sample_pass *samples)
{
    bounded_hold_reset_samples(samples);
    return bounded_hold_begin(bank, fan, pass);
}

/* Latch a native exception or unit change even if another task later clears
 * its source. Only the owner executing this pass writes the latch. */
void bounded_hold_exclude(struct hold_pass *pass)
{
    pass->duration_ms = 0;
    pass->can_publish = false;
}

/* Keep each entry freestanding without a call relocation in the ARM text. */
static inline __attribute__((always_inline)) uint8_t select_eligible(struct hold_pass *pass, const struct elapsed_clock *clock,
                                      uint32_t record_id, uint32_t resolved_bank,
                                      uint32_t prior_register, uint8_t demand)
{
    struct channel_hold *channel = pass->channel;
    /* Same low/high pair order as the native reader. On a carry, allow
     * the stock store immediately instead of looping for a stable pair. */
    (void)clock->low;
    uint32_t first_high = clock->high;
    uint32_t low = clock->low;
    uint32_t high = clock->high;
    if (high != first_high) {
        bounded_hold_exclude(pass);
        return demand;
    }
    uint64_t now_us = ((uint64_t)high << 32) | low;
    pass->can_publish = true;
    /* An intervening native writer can restore its cached request. Accept the
     * current request when stock's own byte read no longer matches our issue. */
    bool recent = pass->was_seeded && channel->record_id == record_id && channel->register_bank == resolved_bank &&
                  prior_register == channel->issued &&
                  now_us >= channel->last_us &&
                  now_us - channel->last_us <= 10000000;
    channel->last_us = now_us;
    channel->record_id = record_id;
    channel->register_bank = resolved_bank;
    if (recent && demand != 0 && demand < channel->issued &&
        channel->issued - demand <= MAX_EXTRA_COUNTS) {
        if (channel->held_issues == 0)
            channel->start_us = now_us;
        if (channel->held_issues < MAX_HELD_ISSUES &&
            now_us - channel->start_us < pass->duration_ms * 1000U) {
            ++channel->held_issues;
            return channel->issued;
        }
    }
    channel->issued = demand;
    channel->held_issues = 0;
    return demand;
}

/* The sole worker may stage fields in the channel while its seed is invalid.
 * An abandoned issue cannot make those fields eligible for the next pass. */
uint8_t bounded_hold_select(struct hold_pass *pass, const struct fan_issue *issue,
                            const struct elapsed_clock *clock, uint32_t record_id)
{
    const uint8_t demand = issue->duty;
    /* HoloShed's archived fan records select byte registers 19, 20 and 21.
     * Require the complete descriptor and the offset of the resolved store. */
    if (!pass->duration_ms || pass->can_publish || !record_id || issue->mode != 1) {
        bounded_hold_exclude(pass);
        return demand;
    }
    uint32_t expected_register = 15U + pass->fan;
    if (!issue->mapped_bank || issue->resolved_bank != issue->mapped_bank ||
        issue->register_offset != expected_register || issue->descriptor[0] != 0x140c0000U ||
        issue->descriptor[1] != expected_register << 16 || issue->descriptor[2] || issue->descriptor[3] ||
        issue->group != demand || issue->history != demand ||
        (issue->ceiling && pass->was_seeded && pass->channel->issued > issue->ceiling)) {
        bounded_hold_exclude(pass);
        return demand;
    }

    return select_eligible(pass, clock, record_id, issue->resolved_bank, issue->prior_register, demand);
}

/* Native operand words from one ordinary dispatch. Both addresses are opaque. */
struct sampled_issue {
    uint32_t record_id, descriptor_address, mode, history, register_offset;
    uint32_t resolved_bank, mapped_bank, prior_register, operand;
};

_Static_assert(sizeof(struct sampled_issue) == 36 && offsetof(struct sampled_issue, operand) == 32,
               "unexpected sampled issue ABI");

static __attribute__((noinline)) uint32_t select_sampled_issue(struct hold_pass *pass, const struct sampled_issue *issue,
                                     struct sample_pass *samples, const struct elapsed_clock *clock)
{
    unsigned group = bounded_hold_sampled_group(samples, issue->record_id);
    bounded_hold_reset_samples(samples);
    uint32_t demand = issue->operand;
    if (!pass->duration_ms || pass->can_publish || demand > 255 || issue->prior_register > 255 ||
        issue->mode != 1 || issue->history != demand || issue->register_offset != 15U + pass->fan ||
        !bounded_hold_can_sample_record(issue->record_id, issue->descriptor_address,
                                        issue->resolved_bank, issue->mapped_bank) ||
        group != demand) {
        bounded_hold_exclude(pass);
        return demand;
    }
    return select_eligible(pass, clock, issue->record_id, issue->resolved_bank, issue->prior_register, demand);
}

uint32_t bounded_hold_select_sampled(struct hold_pass *pass, const struct sampled_issue *issue,
                                     struct sample_pass *samples, const struct elapsed_clock *clock)
{
    return select_sampled_issue(pass, issue, samples, clock);
}

/* The same worker finishes only a confirmed, ordinary byte issue.
 * A successful no-op, reject, exception or abandoned stack never publishes. */
void bounded_hold_finish(struct hold_bank *bank, struct hold_pass *pass)
{
    if (pass->can_publish && bank->duration_ms == pass->duration_ms &&
        pass->fan >= FIRST_FAN && pass->fan <= LAST_FAN)
        bank->channels[pass->fan - FIRST_FAN].seeded = true;
    bounded_hold_exclude(pass);
}

/* One automatic worker owns all state for its lifetime. The union lets the
 * offline reference comparison exercise both operand formats in the same frame. */
struct fan_worker_frame {
    struct hold_bank bank;
    struct hold_pass pass;
    struct sample_pass samples;
    union {
        struct fan_issue reference;
        struct sampled_issue sampled;
    } issue;
};

/* Test metadata is extracted from the object, never loaded in the guest. */
__attribute__((section(".worker_layout"), used))
static const uint32_t worker_layout[] = {
    sizeof(struct fan_worker_frame), _Alignof(struct fan_worker_frame),
    offsetof(struct fan_worker_frame, bank), offsetof(struct fan_worker_frame, pass),
    offsetof(struct fan_worker_frame, samples), offsetof(struct fan_worker_frame, issue)
};

void bounded_hold_owner_initialize(struct fan_worker_frame *owner)
{
    initialize_worker(&owner->bank, &owner->pass, &owner->samples);
}

uint32_t bounded_hold_owner_select(struct fan_worker_frame *owner, const struct elapsed_clock *clock)
{
    return select_sampled_issue(&owner->pass, &owner->issue.sampled, &owner->samples, clock);
}

bool bounded_hold_owner_configure(struct fan_worker_frame *owner, uint32_t duration_ms)
{
    return bounded_hold_configure(&owner->bank, &owner->pass, duration_ms);
}

/* The sole owner applies configuration between complete grouped passes. */
uint32_t bounded_hold_owner_duration_ms(const struct fan_worker_frame *owner)
{
    uint32_t duration = owner->bank.duration_ms;
    return duration <= 5000 ? duration : 0;
}

bool bounded_hold_owner_begin(struct fan_worker_frame *owner, unsigned fan)
{
    return bounded_hold_begin_sampled(&owner->bank, fan, &owner->pass, &owner->samples);
}

void bounded_hold_owner_capture(struct fan_worker_frame *owner, unsigned kind, uint32_t source, uint32_t value)
{
    bounded_hold_capture(&owner->samples, kind, source, value);
}

void bounded_hold_owner_exclude(struct fan_worker_frame *owner)
{
    bounded_hold_exclude(&owner->pass);
}

/* At the ordinary dispatcher return, stock still has the raw store operands
 * and its access status. Confirm only the staged issue for this channel. */
void bounded_hold_owner_finish(struct fan_worker_frame *owner, uint32_t status,
                               uint32_t register_address, uint32_t issued_byte)
{
    struct hold_pass *pass = &owner->pass;
    if (pass->can_publish && pass->fan >= FIRST_FAN && pass->fan <= LAST_FAN) {
        struct channel_hold *channel = &owner->bank.channels[pass->fan - FIRST_FAN];
        uint32_t offset = 15U + pass->fan;
        if (!status && register_address >= offset && register_address - offset == channel->register_bank &&
            issued_byte == channel->issued && pass->duration_ms == owner->bank.duration_ms)
            channel->seeded = true;
    }
    bounded_hold_exclude(pass);
}

void bounded_hold_owner_invalidate(struct fan_worker_frame *owner)
{
    bounded_hold_invalidate(&owner->bank, &owner->pass);
}
