"""Verify the beacon workers and the next native HEALTH retry on the 1 ms grid."""

import sys

from check_beacon_start import ACCESS, BEACON, COPY, EXPECTED as PRIOR, LOOKUP, PAGE, PAIR, RESUME, SWITCH, WEB
from check_busy_worker import CALL, CLOCK, COPY as SERVICE
from check_fan_deadline import FAN, TIMER, beacon_retry
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, single

EXPECTED = PRIOR.with_name("beacon-retry.ndjson.gz")
NOTIFIER, LISTENER, PEER = 0x249E3000, 0x249DE000, 0x25EE1000
WAIT = "beacon dispatch worker blocked"
OWNER = "beacon parent waiting on notifier"
STACK = "beacon stack transfer"
POST = "initial task supervisor reply"
RESULT = "HEALTH service lookup result"


def exchange(request: dict, reply: dict, reference: dict, client: int, server: int, sizes: tuple[int, int]) -> None:
    assert request["sender"] == reply["receiver"] == client and request["receiver"] == reply["sender"] == server
    assert request["reference"] == reply["reference"] == reference["reference"]
    assert request["endpoint"] == reply["endpoint"] == reference["target"]
    assert request["peer"] == reply["peer"] and request["tx"] == reply["rx"] and request["rx"] == reply["tx"]
    for record, length in zip((request, reply), sizes, strict=True):
        assert record["length"] == length == sum(record["split"]) == 4 * record["stores"]


def directory(rows: Rows, prior: Rows) -> None:
    lookups = {}
    for task, name, handle, target in (
            (NOTIFIER, "secmgr_service", 288, 0x2637F940), (LISTENER, "beaconService", 289, 0x2637E9C0),
            (NOTIFIER, "beaconService", 292, 0x2637E9C0), (BEACON, "secmgr_service", 293, 0x2637F940),
            (PEER, "webconfig", 150, 0x2637FE00)):
        row = single(rows, LOOKUP, task=task, name=name)
        assert (row["handle"], row["target"], row["response_word"]) == (handle, target, 0)
        lookups[handle] = row
    assert len({r["reference"] for r in lookups.values()}) == 5
    assert [r["response_word"] for r in matching(rows, LOOKUP, name="BB_VCOM_MSG_Q")] == [138] * 5
    a, b, c, d = matching(rows, SERVICE)
    exchange(a, b, lookups[288], NOTIFIER, 0x23844000, (16456, 1880))
    exchange(c, d, lookups[293], BEACON, 0x23844000, (16456, 1880))
    assert rows[rows.index(a)+1]["next_task"] == LISTENER and rows[rows.index(c)+1]["next_task"] == 0x249E9000
    pairs = matching(rows, PAIR)
    assert [r["task"] for r in pairs] == [LISTENER, NOTIFIER]
    previous_receive = matching(prior, PAIR)[-1]["rx"]
    assert all(r["server"] == 0x249E9000 and r["rx"] == previous_receive for r in pairs)
    previous, first, reply, second, last = matching(rows, COPY)
    pending = prior[-3]
    exchange(pending, previous, dict(reference=pending["reference"], target=0x2637FE00), BEACON, WEB, (3080, 3340))
    for send, response in ((first, reply), (second, last)):
        exchange(send, response, lookups[150], PEER, WEB, (3080, 3340))
    assert all("payload" not in r and "path" not in r and "digest" not in r for r in rows)


def workers(rows: Rows, prior: Rows) -> None:
    assert rows[0]["event"] == RESUME and rows[0]["task"] == prior[-1]["next_task"] == NOTIFIER
    assert rows[0]["entry"] == prior[-1]["pc"]
    pages = {r["page"]: r["physical"] for r in matching(prior, PAGE)}
    for row in rows:
        if row["event"] == PAGE:
            assert row["owner"] == 0x247DC000 and row["page"] not in pages
            assert row["physical"] not in pages.values()
            pages[row["page"]] = row["physical"]
        elif row["event"] == ACCESS:
            assert pages.get(row["page"]) == row["physical"]
            assert 0 <= row["offset"] <= 4096 - row["size"]
    assert len(pages) == 53
    queue = matching(rows, WAIT)
    assert [r["depth"] for r in queue] == list(range(1, 9))
    assert len({r["request"] for r in queue}) == len({r["task"] for r in queue}) == 8
    for i, row in enumerate(queue):
        switch = rows[rows.index(row)-1]
        assert switch["event"] == SWITCH and switch["operation"] == 153 and switch["state"] == 21
        assert switch["task"] == row["task"] and switch["next_task"] == row["selected"]
        assert row["semaphore"] == queue[0]["semaphore"] and switch["handle"] == row["handle"] == 145
        if i:
            assert queue[i-1]["selected"] == row["task"]
    wait = single(rows, OWNER, task=BEACON, handle=287)
    assert wait["owner"] == NOTIFIER
    ops = matching(rows, POST, partition=33, handle=287)
    assert [(r["operation"], r["status"]) for r in ops] == [(153, 0), (88, 0), (88, 0)]
    assert rows.index(ops[0]) < rows.index(wait) < rows.index(ops[1]) < rows.index(ops[2])
    frames = matching(rows, STACK)
    assert all(r["task"] == LISTENER and r["receiver"] == 0x26380440 for r in frames)
    assert [(r["cursor"], r["length"], r["stores"], r["updates"]) for r in frames] == [
        (0x19CFEC, 7, 4, 7)] + [(0x19CFE0, 32, 8, 3), (0x19CFB8, 32, 8, 67), (0x19CFB0, 32, 8, 3)] * 2


def check(rows: Rows) -> None:
    assert len(rows) == 1644
    prior = load_rows(PRIOR)
    workers(rows, prior)
    directory(rows, prior)
    calls = matching(rows, CALL)
    assert [r["index"] for r in calls] == [11, 11, 11, 17, 5, 5, 20, 5, 5, 526] + [5]*4 + [17] + [5]*5 + [11] + [5]*7
    timer = load_rows(PRIOR.with_name("busy-grid.ndjson.gz"))[-1]
    wait = beacon_retry(rows, timer, matching(prior, CLOCK)[-1]["now"])
    assert wait["task"] == FAN and wait["handle"] == TIMER and wait["deadline"] == 557091025323


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESUME, "entry"), (ACCESS, "physical"), (LOOKUP, "target"), (WAIT, "depth"),
                (OWNER, "owner"), (SERVICE, "reference"), (PAIR, "rx"), (COPY, "tx"), (STACK, "updates"),
                (CLOCK, "counter"), (CLOCK, "target"), (CALL, "operation"), (CALL, "index"), (RESULT, "result")]
    verify(EXPECTED, "BEACON_RETRY", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
