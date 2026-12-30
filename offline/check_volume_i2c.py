"""Follow both HEALTH power clients across expiry of the earlier I²C timer."""

import sys

import check_fan_retry_trace as retry
import check_peci_domains_trace as domains
import check_volume_retry as prior
from check_peci_clients_trace import verify
from check_volume_interface import Rows, load_rows, matching, ordered, single

EXPECTED = prior.EXPECTED.with_name("volume-i2c.ndjson.gz")
IDLE = "timer blocked into idle"
REPLY = "EEPROM reply started"
TRANSFER = "RTC queued transfer"
CACHE = "EEPROM cache client instruction"
POLL = "EEPROM poll instruction"
END = "svcsILO poll boundary"


def check_clock(rows: Rows, pair: dict, counter: int) -> dict:
    """Validate idle deliveries against the paired worker's absolute deadline.

    Args:
        rows: All turns since the first fan rearm.
        pair: Previous I²C queue snapshot including starting Q32 time.
        counter: Previous modeled counter sample in microseconds.

    Returns:
        The first delivery reaching the I²C deadline.
    """
    ticks = matching(rows, prior.TICK)
    assert len(ticks) == 925 and len(matching(rows, prior.SAMPLE)) == 850
    crossing = rows.index(ticks[-3])
    start = dict(now=pair["now"], counter=counter)
    expiry = prior.check_grid(rows[:crossing + 1], start, pair["deadline"])
    assert expiry["now"] == pair["deadline"] + 4295
    assert ticks[-2]["counter"] == expiry["counter"] + 1
    assert ticks[-2]["now"] == expiry["now"] + 4295
    last = matching(rows, prior.SAMPLE)[-1]
    assert last["health_deadline"] == ticks[-2]["now"] + retry.DELAY
    assert last["base"] == ticks[-2]["counter"] and last["delay"] == 1000
    assert last["counter"] == ticks[-1]["counter"] == last["base"] + last["delay"]
    assert ticks[-1]["now"] - ticks[-2]["now"] == 4294967
    ordered(rows, expiry, ticks[-2], last, ticks[-1])
    for i, row in enumerate(rows):
        if row["event"] == IDLE:
            assert rows[i + 1]["event"] in (prior.SAMPLE, prior.TICK)
            assert rows[i + 1]["task"] == row["task"]
    return expiry


def check_retries(rows: Rows, task: int, handle: int, initial: dict) -> None:
    """Pair each native lookup with its caller and subsequent timer wait.

    Args:
        rows: Scheduled work through I²C completion.
        task: Parent or fan worker from the previous trace.
        handle: Timer handle in HEALTH.
        initial: Last fan wait before this trace.
    """
    fan = handle == initial["handle"]
    returns = retry.COMMON + [0x83544] + ([0x392F0] if fan else [0x3F04C, 0x157AC]) + [0x17A3EE4]
    frames = matching(rows, retry.STACK, task=task)
    lookups = matching(rows, retry.LOOKUP, task=task)
    results = matching(rows, retry.RESULT, task=task)
    arms = matching(rows, retry.SUPERVISOR, partition=8, operation=70, handle=handle)
    waits = [r for r in rows if r["event"] in (retry.WAIT, IDLE) and r["task"] == task]
    assert len(frames) == 12 and len(lookups) == len(results) == len(arms) == len(waits) == 6
    assert sum(w["event"] == IDLE for w in waits) == 2
    times = {}
    now = None
    for row in rows:
        if row["event"] == prior.TICK:
            now = row["now"]
        times[id(row)] = now
    deadline = initial["deadline"]
    offsets = []
    sequence = []
    for call, end, lookup, result, arm, wait in zip(
            frames[::2], frames[1::2], lookups, results, arms, waits, strict=True):
        assert call["returns"] == end["returns"] == returns
        assert (call["pc"], call["result"], end["pc"]) == (0x1881864, 0, 0x18818BC)
        assert lookup["name"] == result["name"] == "pwrmgr_api"
        assert end["result"] == lookup["response_word"] == result["result"] == 138
        assert result["pointer"] == 0x838BC and arm["status"] == 0
        assert wait["handle"] == handle and wait["remaining_q32"] == retry.DELAY
        if fan:
            offsets.append(times[id(lookup)] - deadline)
        deadline = times[id(wait)] + wait["remaining_q32"]
        if wait["event"] == IDLE:
            assert wait["deadline"] == deadline
            if fan:
                assert wait["record"] == initial["record"]
        sequence.extend([call, lookup, end, result, arm, wait])
    ordered(rows, *sequence)
    if fan:
        assert offsets == [42949, 47245, 47245, 42949, 42950, 42950]


def check(rows: Rows, previous: Rows) -> None:
    """Connect the original endpoints to the status seen by the polling client.

    Args:
        rows: Continuation following the fan rearm.
        previous: Fan retry evidence containing the original I²C endpoints.
    """
    pair = previous[-1]
    lock = previous[-3]
    fan = lock["task"]
    parent = matching(previous, retry.WAIT, handle=66)[0]["task"]
    assert parent != fan
    assert (rows[0]["task"], rows[0]["partition"], rows[0]["entry"]) == (0x2264B000, 6, 0x1780A28)
    domains.dispatches(rows, None, starts_count=1235, switches=310)
    expiry = check_clock(rows, pair, previous[-2]["counter"])
    initial = single(previous, IDLE, task=fan, handle=407)
    check_retries(rows, fan, 407, initial)
    check_retries(rows, parent, 66, initial)
    for partition, name in ((20, "hostService"), (17, "iLOService")):
        assert len(matching(rows, retry.LOOKUP, partition=partition, name=name, response_word=138)) == 7
    assert not matching(rows, "HEALTH fan output or release site")
    worker, client = pair["worker"], pair["client"]
    wake = matching(rows, retry.RESUME, task=worker)[0]
    reply = single(rows, REPLY, task=worker, client=client, sender=pair["rx"], receiver=pair["tx"])
    copy = single(rows, "native single-page service copy", task=worker, worker=client, tx=pair["rx"],
                  rx=pair["tx"], length=1032, declared=1032, advance=16, reply=1, status_word=29)
    transfer = single(rows, TRANSFER, sender=pair["waiting"], receiver=worker,
                      tx=pair["queued"], rx=pair["rx"], size=1116)
    gpio = single(rows, retry.LOOKUP, partition=9, task=worker, name="GpioService", handle=207, response_word=0)
    cache = single(rows, CACHE, task=client, pc=0x24D1C, r0=0, reply=copy["reply_address"], status_word=29)
    poll = single(rows, POLL, task=client, pc=0x175F0, count=8, r0=29)
    arm = single(rows, retry.SUPERVISOR, partition=25, operation=70, handle=214, status=0)
    switch = single(rows, retry.SWITCH, task=client, operation=153, handle=214, next_task=worker)
    wait = single(rows, retry.WAIT, task=client, handle=214, remaining_q32=21474836)
    boundary = single(rows, END, task=client, now=matching(rows, prior.TICK)[-1]["now"],
                      fan=fan, semaphore=lock["record"], owner=fan, state=21)
    ordered(rows, expiry, wake, reply, copy, transfer, gpio, cache, poll, arm, switch, wait, boundary)
    assert rows[-6:-4] == [wait, boundary] and rows[-4:-1] == previous[-5:-2]
    assert rows[-1] == dict(previous[-2], counter=matching(rows, prior.TICK)[-1]["counter"])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(prior.EXPECTED)
    controls = [(retry.RESUME, "entry"), (retry.SWITCH, "pc"), (prior.TICK, "counter"),
                (prior.SAMPLE, "health_deadline"), (prior.SAMPLE, "delay"), (IDLE, "task"),
                (REPLY, "sender"), (REPLY, "receiver"), (TRANSFER, "sender"), (TRANSFER, "tx"),
                (TRANSFER, "size"), (CACHE, "r0"), (CACHE, "reply"), (CACHE, "status_word"),
                (POLL, "count"), (POLL, "r0"), (END, "semaphore"), (END, "owner"),
                (prior.startup.TABLE, "count"), (prior.startup.TABLE, "counter")]
    verify(EXPECTED, "VOLUME_I2C", lambda rows: check(rows, previous), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
