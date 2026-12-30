"""Verify consecutive acknowledgement attempts against the shared RTC and fan history."""

import sys

from check_eeprom_queue_trace import (
    ACK, BLOCK, BOUNDARY, COPY, DELAY, EXPECTED as PRIOR, LOOKUP, POLL, RETRYING,
    RETURN, RTC, WAIT,
)
from check_peci_start_trace import Rows, load_rows, matching, single
from check_thermal_workers_trace import ordered
from check_eeprom_frames import TASKS, check_stack, dispatch
from check_peci_clients_trace import verify

EXPECTED = PRIOR.with_name("eeprom-cycles.ndjson.gz")
BACKLOG = "VRD queued behind BLACKBOX"
FRAME = "continued EEPROM frames"
LOCAL = "local event reply"


def check_attempt(rows: Rows, queue: dict, start: dict, count: int, end_state: int, *,
                  timer_handle: int = 189) -> tuple[dict, dict]:
    client, worker, rtc = queue["client"], queue["worker"], queue["rtc"]
    request, rx, tx = queue["request"], queue["rx"], queue["tx"]
    first = single(rows, COPY, task=worker, worker=rtc, tx=rx, rx=tx, length=1032,
                   status_word=29, request_offset=9)
    ack = single(rows, ACK, sender=client, receiver=worker, tx=request, rx=rx, size=1116)
    returned = single(rows, "RTC returns to I2C queue", task=rtc, request=tx, server=queue["server"], depth=1)
    second = single(rows, COPY, task=worker, worker=client, tx=rx, rx=request, length=1032,
                    status_word=29, request_offset=0)
    again = single(rows, RTC, sender=rtc, receiver=worker, tx=tx, rx=rx, size=1116)
    result = single(rows, RETURN, task=client, pc=0x24D1C, r0=0, status_word=29, reply=second["reply_address"])
    failed = single(rows, POLL, task=client, pc=0x175F0, count=count, r0=29)
    timer, = [r for r in rows if r["event"] in (WAIT, BLOCK) and r["task"] == client]
    assert timer["handle"] == timer_handle and timer["remaining_q32"] == 21474836
    before, after = matching(rows, BOUNDARY)
    assert before["state"] == 21 and after["state"] == end_state
    for edge in (before, after):
        assert edge["owner"] == edge["fan"] == start["fan"]
        assert edge["semaphore"] == start["semaphore"] and edge["task"] == client
    assert start["now"] < before["now"] < after["now"]
    assert timer["remaining_q32"] <= after["now"] - before["now"] < 6 * (1 << 32) // 1000
    ordered(rows, first, ack, returned, second, again, result, failed, timer, before, after)
    fan = start["fan"]
    requests = matching(rows, LOOKUP, task=fan, name="pwrmgr_api")
    waits = [r for r in rows if r["event"] in (WAIT, BLOCK) and r["task"] == fan]
    assert len(requests) == len(waits) > 0 and all(r["response_word"] == 138 for r in requests)
    assert all(r["handle"] == 407 and r["remaining_q32"] == DELAY for r in waits)
    assert not matching(rows, "HEALTH fan output or release site")
    return before, after


def check_cycle(rows: Rows, queue: dict, start: dict, count: int, *, timer_handle: int = 189) -> None:
    before, after = check_attempt(rows, queue, start, count, 21, timer_handle=timer_handle)
    client, request = queue["client"], queue["request"]
    sending = single(rows, POLL, task=client, pc=0x175EC, count=count - 1, r0=2, caller=207)
    requeued = single(rows, RETRYING, task=client, request=request)
    assert rows[-1] is after
    ordered(rows, before, sending, requeued, after)



def check_gpio(rows: Rows) -> None:
    """Tie the GPIO work to the original paired records and three waiting clients."""
    backlog = single(rows, BACKLOG)
    worker, rx = backlog["worker"], backlog["rx"]
    assert worker == backlog["selected"] == 0x23240000
    assert backlog["paired"] == 0x24BFE000 and backlog["task"] == 0x22601000
    members = {partition: (client, record) for partition, client, record in backlog["members"]}
    assert len(backlog["members"]) == 3 and set(members) == {5, 9, 25}
    assert members[5] == (backlog["task"], backlog["request"])
    traffic = [r for r in matching(rows, COPY) if worker in (r["task"], r["worker"])]
    expected = [(worker, backlog["paired"], rx, backlog["tx"], 515)]
    for partition in (9, 5, 25):
        client, tx = members[partition]
        expected.extend([(client, worker, tx, rx, 12), (worker, client, rx, tx, 515)])
    assert [(r["task"], r["worker"], r["tx"], r["rx"], r["length"]) for r in traffic[:7]] == expected
    blocks = []
    for row in rows:
        if row["event"] == "discarded GPIO store" and row["offset"] == 0xB8:
            assert row["task"] == worker and row["width"] == 2 and row["value"] == 0
            blocks.append((row, []))
        elif row["event"] == "modeled GPIO sample" and row["offset"] == 0xB8:
            assert row["task"] == worker and row["width"] == 2 and row["pc"] == 0x10A78
            blocks[-1][1].append(row["value"])
    assert len(blocks) > 3 and all(values == [0, 0] for _, values in blocks[:-3])
    for (_, values), count in zip(blocks[-3:], (2, 128, 2), strict=True):
        assert values == [i << 8 for i in range(count)]
    ordered(rows, blocks[-4][0], backlog, blocks[-3][0], *traffic[:4], blocks[-2][0], *traffic[4:7],
            blocks[-1][0])
    client, _ = members[25]
    delivered = single(rows, "provider event without object", task=client, worker=0x240B1000, length=40)
    reply = single(rows, LOCAL, task=delivered["worker"], client=client, request=delivered["tx"],
                   receive=delivered["rx"], value=22)
    ordered(rows, traffic[6], delivered, reply)


def check(rows: Rows, prior: Rows, launch: dict) -> None:
    start = prior[-1]
    check_cycle(rows, prior[0], start, 7)
    check_gpio(rows)
    for task, name in [(start["fan"], "pwrmgr_api"), (581074944, "pwrmgr_api"),
                       (597229568, "hostService"), (593616896, "iLOService")]:
        assert [r["response_word"] for r in matching(rows, LOOKUP, task=task, name=name)] == [138] * 39
    for frame, poll in zip(matching(rows, FRAME), matching(rows, POLL), strict=True):
        assert frame["task"] == poll["task"] == launch["child"]
        assert (frame["pc"], frame["count"]) == (poll["pc"], poll["count"])
        check_stack(frame["frames"], launch["sp"], frame["sp"], False)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(PRIOR)
    launch = dispatch(load_rows(TASKS))
    controls = [(BACKLOG, "tx"), (BACKLOG, "request"), (LOCAL, "receive"), (FRAME, "sp"),
                (ACK, "rx"), (RETURN, "status_word"), (BOUNDARY, "owner"), (POLL, "count")]
    verify(EXPECTED, "EEPROM_CYCLES", lambda rows: check(rows, prior, launch), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
