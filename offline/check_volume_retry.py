"""Verify the populated fan retry and distinguish the pending I²C clients."""

import sys

import check_fan_retry_trace as retry
import check_peci_domains_trace as domains
import check_volume_fan as startup
from check_peci_clients_trace import verify
from check_volume_interface import Rows, load_rows, matching, ordered, single

EXPECTED = startup.EXPECTED.with_name("volume-retry.ndjson.gz")
PAIR = "I2C pair during fan discovery"
TICK = "idle clock delivery"
SAMPLE = "modeled idle sample"


def check_pair(samples: Rows, smif: Rows, timeout: Rows, scan: Rows, final: int) -> None:
    """Match both queue observations to the earlier sender, receiver and timer.

    Args:
        samples: Queue state on either side of the retry.
        smif: Original EEPROM request and its worker.
        timeout: First PECI wait during which the clock client queued.
        scan: Second PECI transaction containing the latest I²C timer arm.
        final: Actual Q32 time when the fan blocked again.
    """
    first, last = samples
    queued = single(timeout, "RTC worker queued before idle", handle=94, depth=1)
    paired = matching(smif, "native single-page service copy", length=1116, reply=0)[-1]
    timer = matching(scan, "timer blocked into idle", partition=9, handle=47)[-1]
    assert paired["worker"] == timer["task"] and timer["remaining_q32"] == 1 << 32
    previous = matching(scan, TICK)[-1]
    assert previous["now"] < final < timer["deadline"]
    assert first == dict(event=PAIR, stage="initial", worker=timer["task"], server=queued["server"],
                         client=paired["task"], tx=paired["tx"], rx=paired["rx"], waiting=queued["task"],
                         queued=queued["request"], timer=timer["record"], now=previous["now"],
                         deadline=timer["deadline"])
    assert last == dict(first, stage="rearm", now=final)


def check_grid(rows: Rows, previous: dict, deadline: int) -> dict:
    """Compare every delivered tick to the modeled idle grid.

    Args:
        rows: Scheduled turns up to and including the first deadline crossing.
        previous: Last observed delivery before the first wait.
        deadline: Q32 deadline read from the kernel timer.

    Returns:
        First delivery at or beyond the requested deadline.
    """
    now, counter = previous["now"], previous["counter"]
    for i, event in enumerate(rows):
        if event["event"] == SAMPLE:
            delivery = rows[i + 1]
            assert delivery["event"] == TICK and delivery["task"] == event["task"]
            assert event["counter"] == delivery["counter"] and event["base"] == counter
            assert event["health_deadline"] == deadline
            assert event["delay"] == min(1000, ((deadline - now) * 1000000 + (1 << 32) - 1) >> 32)
        elif event["event"] == TICK:
            step = rows[i - 1]["delay"] if rows[i - 1]["event"] == SAMPLE else 1
            assert now < deadline and 0 < step <= 1000 and event["counter"] == counter + step
            assert abs((event["now"] - now) * 1000000 - (step << 32)) < 2000000
            now, counter = event["now"], event["counter"]
    assert deadline <= now <= deadline + 4295
    return matching(rows, TICK)[-1]


def check_fan(rows: Rows, prior: Rows, workers: Rows, expiry: dict) -> None:
    """Follow both HEALTH clients and prove the fan blocks directly into Idle.

    Args:
        rows: Scheduled turns ending at the first fan rearm.
        prior: Original launch, semaphore and table evidence.
        workers: Thermal registration preceding fan startup.
        expiry: First clock delivery across the requested fan deadline.
    """
    fan = prior[-1]["task"]
    parent = prior[-6]["next_task"]
    assert rows[0]["task"] == parent
    retry.workers(rows, workers, prior, parent, references=(274, 106))
    start, host, end, before, power, after, delay = retry.service_retries(rows)
    first, resumed, returned = matching(rows, retry.STACK, task=parent)
    assert [frame["pc"] for frame in (first, resumed, returned)] == [0x18818BC, 0x1881864, 0x18818BC]
    assert first["returns"] == resumed["returns"] == returned["returns"] == retry.COMMON + [
        0x83544, 0x3F04C, 0x157AC, 0x17A3EE4]
    assert first["result"] == returned["result"] == 138
    initial, repeated = matching(rows, retry.RESULT, task=parent, name="pwrmgr_api")
    assert initial["result"] == repeated["result"] == 138
    sleep, another = matching(rows, retry.WAIT, task=parent, handle=66)
    assert sleep["remaining_q32"] == another["remaining_q32"] == retry.DELAY
    parallel = single(rows, retry.LOOKUP, task=parent, name="pwrmgr_api", response_word=138)
    wake, blocked = matching(rows, retry.OWNER)
    assert wake["blocked"] is False and blocked["blocked"] is True
    assert wake["now"] == expiry["now"] == wake["deadline"] + 4295
    assert blocked["deadline"] == wake["deadline"] and rows[-1] is blocked
    lock = single(prior, retry.SEM, task=fan, depth=1)
    for record in (wake, blocked):
        assert record["owner"] == record["task"] == fan and record["slot"] == lock["record"]
        assert record["depth"] == 1 and record["timer"] == 0x229F2840
    call, result = matching(rows, retry.STACK, task=fan)
    assert call["returns"] == result["returns"] == retry.COMMON + [0x83544, 0x392F0, 0x17A3EE4]
    assert (call["pc"], result["pc"], result["result"]) == (0x1881864, 0x18818BC, 138)
    lookup = single(rows, retry.LOOKUP, task=fan, name="pwrmgr_api", response_word=138)
    read = single(rows, retry.RESULT, task=fan, name="pwrmgr_api", pointer=0x838BC, result=138)
    arm = single(rows, retry.SUPERVISOR, partition=8, operation=70, handle=407, status=0)
    wait = single(rows, "timer blocked into idle", task=fan, handle=407, record=wake["timer"],
                  remaining_q32=retry.DELAY, deadline=wake["now"] + retry.DELAY)
    tick = single(rows, TICK, task=fan, handle=407, operation=153, now=blocked["now"])
    assert rows[-3:] == [wait, tick, blocked]
    assert tick["counter"] == expiry["counter"] + 1 and tick["now"] == expiry["now"] + 4295
    assert not matching(rows, "HEALTH fan output or release site")
    ordered(rows, first, initial, sleep, before, power, after, delay, start, host, end, expiry, resumed, parallel,
            call, lookup, wake, returned, repeated, another, result, read, arm, wait, tick, blocked)


def check(rows: Rows, smif: Rows, timeout: Rows, reports: Rows) -> None:
    """Verify the real task through rearm, including all pending object identities.

    Args:
        rows: New events through the second timer wait and queue sample.
        smif: Populated provider registrations and transfers.
        timeout: Transactions during the first PECI timeout.
        reports: Second PECI scan, thermal activation and first fan wait.
    """
    scan, workers, child = (report["events"] for report in reports)
    initial, final = matching(rows, PAIR)
    assert rows[0] is initial and rows[-1] is final
    turns = rows[1:-5]
    domains.dispatches(turns, child[-6], starts_count=503, switches=360)
    previous = matching(scan, TICK)[-1]
    deadline = matching(turns, retry.OWNER)[0]["deadline"]
    assert deadline == previous["now"] + retry.DELAY
    expiry = check_grid(turns[:-2], previous, deadline)
    check_fan(turns, child, workers, expiry)
    delivery = turns[-2]
    check_pair([initial, final], smif, timeout, scan, delivery["now"])
    assert rows[-5:-2] == child[-4:-1]
    assert rows[-2] == dict(child[-1], counter=delivery["counter"])
    for task in (initial["client"], initial["worker"], initial["waiting"]):
        assert not matching(turns, retry.RESUME, task=task)


def main(log: str | None) -> None:
    """Check archived evidence or a raw log from a fresh cold replay.

    Args:
        log: Optional log path for the newly executed schedule.
    """
    smif = load_rows(startup.first.SMIF)[-1]["events"]
    timeout = load_rows(startup.first.EXPECTED)
    reports = load_rows(startup.EXPECTED)

    def validate(rows: Rows) -> None:
        check(rows, smif, timeout, reports)

    changes = [(retry.STACK, "result"), (retry.RESULT, "result"), (retry.CALL, "lr"),
               (retry.SWITCH, "pc"), (retry.WAIT, "remaining_q32"), (retry.SPD, "value"),
               (retry.TRANSFER, "acquired"), (retry.OWNER, "depth"), (retry.OWNER, "owner"),
               (retry.OWNER, "slot"), (retry.OWNER, "timer"), (retry.OWNER, "deadline"),
               (TICK, "counter"), (SAMPLE, "health_deadline"), (SAMPLE, "delay"),
               (startup.LOCK, "owner"), (startup.TABLE, "count"), (startup.TABLE, "counter")]
    changes.extend((PAIR, key) for key in ("worker", "client", "tx", "rx", "waiting", "queued",
                                          "timer", "server", "deadline", "now"))
    verify(EXPECTED, "FAN_RETRY", validate, changes, log)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    main(sys.argv[1] if len(sys.argv) == 2 else None)
