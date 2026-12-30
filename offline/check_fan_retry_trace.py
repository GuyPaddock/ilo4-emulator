"""Tie the first recurring fan wait to its original timer and power-manager caller."""

import sys

from check_fan_startup_trace import EXPECTED as START, RESULT, SEM, THERMAL
from check_peci_clients_trace import verify
from check_peci_start_trace import (
    CALL, LOOKUP, RESUME, Rows, SUPERVISOR, SWITCH, load_rows, matching, single,
)
from check_peci_timeout_trace import EXPECTED as TIMEOUT
from check_rom_trace import EXPECTED as ROM, COPY, check_eeprom
from check_thermal_workers_trace import READY, WAIT, entry, ordered

EXPECTED = START.with_name("fan-retry.ndjson.gz")
STACK = "fan retry caller stack"
OWNER = "fan retry ownership"
SPD = "HEALTH SPD selector read"
GPIO = "GPIO modeled latch change"
TRANSFER = "provider event with endpoint transferred"
DELAY = 1 << 29
COMMON = [0x1881E14, 0x18821E0, 0x1882258]


def workers(rows: Rows, thermal: Rows, prior: Rows, parent: int, *,
            references: tuple[int, int] = (230, 231)) -> None:
    """Check the priority-126 handoffs and service work before timer expiry."""
    tsod = single(thermal, READY, name="DIMM TSOD bbx")
    spd = single(thermal, READY, name="DIMM SPD bbx")
    entry(rows, tsod, 0x1782BFC, 0x46458, 64)
    entry(rows, spd, 0x448E4, 0x465A0, 568)
    first, second = tsod["child"], spd["child"]
    switch = single(rows, SWITCH, task=parent, operation=153, handle=66, next_task=first)
    reply = single(rows, LOOKUP, task=first, name="BLACKBOX", response_word=0, previous_total=407,
                   handle=408, new_total=408)
    selector = single(rows, SPD, task=second, physical=0x80200070, pc=0x834B4, value=0)
    sleeping = single(rows, WAIT, task=second, handle=409, remaining_q32=1 << 32)
    done = single(rows, WAIT, task=first, handle=410, remaining_q32=81 << 32)
    for task in (first, second):
        assert all(row["priority"] == 126 for row in matching(rows, SWITCH, task=task))
    latch = single(rows, GPIO, physical=0xD1000004, previous=128, value=0)
    mc = single(prior, READY, name="mc_poll")["child"]
    transfers = matching(rows, TRANSFER, task=mc)
    assert [(r["offered"], r["acquired"], r["length"]) for r in transfers] == [
        (368, references[0], 40), (411, references[1], 40)]
    ordered(rows, switch, reply, selector, sleeping, done, latch, *transfers)


def service_retries(rows: Rows) -> tuple[dict, ...]:
    """Identify the two upstream service callers independently of scheduling order.

    Args:
        rows: Turns during a fan discovery interval.

    Returns:
        Host and power caller stacks, lookup replies and the power retry wait.
    """
    host = single(rows, LOOKUP, partition=17, name="iLOService", response_word=138)
    host_start, host_end = matching(rows, STACK, task=host["task"])
    assert host_start["pc"] == 0x1881864 and host_end["pc"] == 0x18818BC and host_end["result"] == 138
    assert host_start["returns"] == host_end["returns"] == COMMON + [
        0x23894, 0x17138, 0x1720C, 0x1729C, 0x15BA0, 0x15F00, 0x100B4, 0x17A3EE4]
    power = single(rows, LOOKUP, partition=20, name="hostService", response_word=138)
    before, after = matching(rows, STACK, task=power["task"])
    assert before["pc"] == 0x1881864 and after["pc"] == 0x18818BC and after["result"] == 138
    assert before["returns"] == after["returns"] == COMMON + [
        0x59570, 0x1D544, 0x3EB04, 0x22704, 0x10630, 0x17A3EE4]
    delay = single(rows, WAIT, task=power["task"], handle=47, remaining_q32=DELAY)
    return host_start, host, host_end, before, power, after, delay


def check(rows: Rows, prior: Rows, thermal: Rows) -> None:
    """Follow the fan through the clock delivery, directory lookup and timer rearm."""
    fan, parent = prior[-1]["task"], prior[-2]["next_task"]
    acquired = single(prior, SEM, task=fan, depth=1)
    assert prior[-1]["handle"] == 407 and prior[-1]["remaining_q32"] == DELAY
    assert rows[0]["event"] == RESUME and rows[0]["task"] == parent
    workers(rows, thermal, prior, parent)
    parent_frame = single(rows, STACK, task=parent, pc=0x18818BC, result=138)
    assert parent_frame["returns"] == COMMON + [0x83544, 0x3F04C, 0x157AC, 0x17A3EE4]
    first = single(rows, RESULT, task=parent, name="pwrmgr_api", result=138)
    waiting = single(rows, WAIT, task=parent, handle=66, remaining_q32=DELAY)
    host_start, host, host_end, before, power, after, delay = service_retries(rows)
    wakes = matching(rows, OWNER)
    assert [row["blocked"] for row in wakes] == [False, True]
    deadline = wakes[0]["deadline"]
    for row in wakes:
        assert row["owner"] == row["task"] == fan and row["depth"] == 1 and row["slot"] == acquired["record"]
        assert row["timer"] == wakes[0]["timer"] and row["deadline"] == row["now"] == deadline
    assert wakes[0]["timer"] == 0x229F2840
    assert matching(rows, "idle clock delivery")[-1]["now"] == deadline
    assert all(r["health_deadline"] == deadline for r in matching(rows, "modeled idle sample"))
    resume, result = matching(rows, STACK, task=fan)
    assert resume["returns"] == result["returns"] == COMMON + [0x83544, 0x392F0, 0x17A3EE4]
    assert resume["pc"] == 0x1881864 and result["pc"] == 0x18818BC and result["result"] == 138
    request = single(rows, LOOKUP, task=fan, name="pwrmgr_api", response_word=138)
    parallel = single(rows, LOOKUP, task=parent, name="pwrmgr_api", response_word=138)
    returned = single(rows, RESULT, task=fan, name="pwrmgr_api", pointer=0x838BC, result=138)
    arm = single(rows, SUPERVISOR, partition=8, operation=70, handle=407, status=0)
    switch = single(rows, SWITCH, task=fan, operation=153, handle=407, state=21, next_task=parent)
    wait = single(rows, WAIT, task=fan, handle=407, remaining_q32=DELAY)
    assert not matching(rows, "HEALTH fan output or release site")
    assert rows[-1] is wakes[-1]
    ordered(rows, parent_frame, first, waiting, host_start, host, host_end, before, power, after, delay, resume, request, wakes[0],
            parallel, result, returned, arm, switch, wait, wakes[-1])


def provider_deadline(rows: Rows) -> None:
    """Locate the next recorded I²C deadline without predicting its response."""
    rom = load_rows(ROM)
    check_eeprom(rom)
    call = matching(rom, COPY, length=1116)[-1]
    assert call["task"] == 0x240A6000
    worker = call["worker"]
    timer = matching(load_rows(TIMEOUT), "timer blocked into idle", task=worker)[-1]
    assert (timer["partition"], timer["handle"], timer["remaining_q32"]) == (9, 47, 1 << 32)
    assert not matching(rows, RESUME, task=worker) and not matching(rows, RESUME, task=call["task"])
    elapsed = timer["deadline"] - rows[-1]["now"]
    assert 0 < elapsed < DELAY
    print(f"Recorded I2C deadline follows the fan retry by {elapsed * 1000 / 2**32:.3f} ms.")


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    prior, thermal = load_rows(START), load_rows(THERMAL)
    changes = [(STACK, "pc"), (STACK, "result"), (RESULT, "result"), (CALL, "lr"), (LOOKUP, "previous_total"),
               (SPD, "physical"), (SPD, "value"), (SWITCH, "next_task"), (WAIT, "remaining_q32"),
               (GPIO, "previous"), (TRANSFER, "acquired"), (OWNER, "depth"), (OWNER, "slot"),
               (OWNER, "owner"), (OWNER, "timer"), (OWNER, "now"), (OWNER, "deadline")]
    saved = load_rows(EXPECTED)
    provider_deadline(saved)
    for partition in (17, 20):
        # Corrupt both observations consistently to test the caller identity check.
        changed = [dict(row, returns=row["returns"][:-2] + [0, row["returns"][-1]])
                   if row["event"] == STACK and row["partition"] == partition else row for row in saved]
        try:
            check(changed, prior, thermal)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted wrong initial caller for partition {partition}")
    print("Rejected incorrect host and power-manager caller chains.")
    verify(EXPECTED, "FAN_RETRY", lambda rows: check(rows, prior, thermal), changes,
           sys.argv[1] if len(sys.argv) == 2 else None)
