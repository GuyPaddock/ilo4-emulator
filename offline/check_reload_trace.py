"""Check cold HEALTH reload traces, the client error control and the two distinct waits."""

import gzip
import hashlib
import json
from pathlib import Path
import sys

from check_platform_trace import DIRECTORY, EXPECTED as PLATFORM, CALL

EXPECTED = DIRECTORY / "health-reload.ndjson.gz"
READ = "modeled UEFI header read"
HOST = "HEALTH host request"
WAIT = "native peer timer wait"


def read_log(path):
    controls = []
    parent = []
    with path.open() as stream:
        for line in stream:
            if line.startswith("RELOAD_CASE "):
                controls.append(json.loads(line.split(" ", 1)[1]))
            elif line.startswith('{"event":'):
                parent.append(line)
    start = next(i for i, line in enumerate(parent) if f'"{CALL}"' in line) - 1
    return [dict(count=start, sha256=hashlib.sha256("".join(parent[:start]).encode()).hexdigest()),
            *controls, [json.loads(line) for line in parent[start:]]]


def verify_scans(rows, retry):
    """Check reads in order and match each sleep with a kernel timer and a full resumed transfer."""
    uefi = next(r["task"] for r in rows if r["event"] == "UEFI platform dependency")
    addresses = list(range(0x800000, 0x1000000, 65536))
    scans = [(query, attempt) for query in (2, 3) for attempt in range(3)]
    expected = [(q, n, address, 64, 0) for q, n in scans for address in addresses]
    if retry:
        expected.insert(0, (2, 0, addresses[0], 64, 1))
    assert [(r["query"], r["scan"], r["address"], r["length"], r["status"])
            for r in rows if r["event"] == READ] == expected
    assert [(r["query"], r["scan"], r["retries"], r["delay"], r["result"])
            for r in rows if r["event"] == "UEFI scan before sleep"] == [
                (q, n, 2, 100, 3) for q, n in scans]
    waits = [i for i, r in enumerate(rows) if r["event"] == WAIT and r["task"] == uefi]
    assert len(waits) == 6
    wakeups = []
    for pos in waits:
        assert (rows[pos]["handle"], rows[pos]["remaining_q32"]) == (82, (1 << 32) // 10)
        resume = next(i for i in range(pos + 1, len(rows)) if rows[i].get("task") == uefi)
        assert rows[resume]["event"] == "partition resumed with verified initial mapping"
        clocks = [r for r in rows[pos:resume] if r["event"] == "clock during UEFI wait"]
        assert clocks and all(c["target"] == clocks[-1]["deadline"] for c in clocks)
        assert all(c["deadline"] < c["target"] for c in clocks[:-1])
        wakeups.append(clocks[-1]["counter"])
    assert wakeups == [8477042 + 100000 * n for n in range(1, 7)]
    arms = [r for r in rows if r["event"] == "preempted timer arm"]
    splits = [r for r in rows if r["event"] == "resumed timer operation"]
    assert [r["handle"] for r in arms] == [49, 63, 86, 47]
    assert len({r["task"] for r in arms}) == 4
    # Two interrupted timers per delayed reply. Only the first reply spans a prefix change.
    replies = [i for i, r in enumerate(rows) if r["event"] == "HEALTH received UEFI data"]
    first, second = replies
    assert rows.index(splits[1]) < first < rows.index(arms[2]) < rows.index(splits[3]) < second
    lookups = [(25, "__ghs_VFSClientConnection"), (34, "smif_service"),
               (26, "NetworkService"), (41, "NetworkService")]
    for arm, split, source in zip(arms, splits, lookups, strict=True):
        pos = rows.index(arm)
        switch = rows[pos - 1]
        assert switch["event"] == "native task switch" and switch["operation"] == 70
        assert (switch["task"], switch["handle"]) == (arm["task"], arm["handle"])
        lookup = next(r for r in reversed(rows[:pos]) if r["event"] == "runtime resource lookup reply"
                      and r["task"] == arm["task"])
        assert (lookup["partition"], lookup["name"]) == source and lookup["response_word"] == 138
        assert switch["partition"] == lookup["partition"] and switch["next_task"] != arm["task"]
        assert arm["duration"] == 1 << 29
        assert (arm["task"], arm["handle"]) == (split["task"], split["handle"])
        assert rows.index(arm) < rows.index(split)
        remaining = rows[rows.index(split) + 1]
        assert remaining["event"] == WAIT
        assert (remaining["task"], remaining["handle"]) == (arm["task"], arm["handle"])
        # The original 125 ms timer has already run for 10 ms, to within one Q32 tick.
        elapsed = arm["duration"] - remaining["remaining_q32"]
        assert abs(elapsed - (1 << 32) / 100) <= 1
    assert [r["length"] for r in rows if r["event"] == "UEFI response copied"] == [152] * 3
    responses = [r for r in rows if r["event"] == "UEFI lookup response"]
    assert [(r["query"], r["status"], r["physical"]) for r in responses] == [
        (2, 3, 0x22928000), (3, 3, 0x22928000)]
    assert responses[0]["digest"] == responses[1]["digest"]
    # Compare the reply observer to the scheduler on each side of the blocked call.
    _, *requests = [i for i, r in enumerate(rows) if r["event"] == "HEALTH UEFI delivery"]
    for send, receive in zip(requests, replies, strict=True):
        task = rows[send]["task"]
        frames = [i for i, r in enumerate(rows[:receive])
                  if r["event"] == "partition resumed with verified initial mapping" and r["task"] == task]
        assert frames[-2] < send < frames[-1] == receive - 1
        before, after = rows[frames[-2]], rows[frames[-1]]
        assert before["prefix"] == rows[receive]["sender_prefix"]
        assert after["prefix"] == rows[receive]["resumed_prefix"]
    assert [(r["query"], r["status"], r["sender_prefix"], r["resumed_prefix"])
            for r in rows if r["event"] == "HEALTH received UEFI data"] == [
                (2, 3, 0x18000000, 0x4000000), (3, 3, 0x4000000, 0x4000000)]
    assert [r["result"] for r in rows if r["event"] == "HEALTH platform load return"] == [0]


def check(data):
    with gzip.open(PLATFORM, "rt") as stream:
        previous = [json.loads(line) for line in stream]
    assert data[0] == previous[0]
    # The last platform continuation diverges at the first modeled header read.
    prefix = previous[-1]
    cut = next(i for i, r in enumerate(prefix) if r["event"] == "UEFI platform dependency") + 2
    assert prefix[cut - 1]["command"] == 5 and prefix[-2]["name"] == "SpiService"
    _, wait, retry, empty = data
    for mode, rows in zip(("wait", "retry", "empty"), data[1:], strict=True):
        assert rows[:cut] == prefix[:cut] and rows[cut]["event"] == READ
        end = rows[-1]
        assert end["event"] == "exploratory reload checkpoint" and end["mode"] == mode
        assert end["counter"] == 9077042 and end["released"] == (mode != "wait")
        verify_scans(rows, mode == "retry")
        health = end["task"]
        request, = [r for r in rows if r["event"] == HOST]
        assert (request["command"], request["key"], request["initial_status"]) == (9, "CQSBKT", 1)
        assert request["transport"] == (None if mode == "wait" else 12)
        suffix = rows[rows.index(request):]
        lookup, = [r for r in suffix if r["event"] == "runtime resource lookup reply" and r["task"] == health]
        assert lookup["response_word"] == 138
        replies = [r for r in suffix if r["event"] == "initial task supervisor reply" and r["partition"] == 8]
        releases = [r["handle"] for r in replies if r["operation"] == 88 and r["status"] == 0]
        released = [r for r in suffix if r["event"] == "HEALTH reload locks released"]
        if mode == "wait":
            assert lookup["name"] == "hostService" and not releases and not released
            assert rows[-2]["event"] == WAIT and rows[-2]["remaining_q32"] == 1 << 29
        else:
            assert releases == [90, 86, 87, 85] and lookup["name"] == "iLOEvents"
            snapshot, = released
            assert snapshot["nonzero"] == 1 and snapshot["descriptor"] == 0
            assert snapshot["table"] == hashlib.sha256(bytes(0x1f40) + b"\x01" + bytes(0x10bf)).hexdigest()
            event, = [r for r in suffix if r["event"] == "HEALTH event call"]
            assert event["code"] == 126 and suffix.index(snapshot) < suffix.index(event) < suffix.index(lookup)
            assert rows[-3]["event"] == "runtime lookup timer armed" and rows[-3]["remaining_q32"] == 5 << 32
            assert rows[-2]["state"] == 21 and rows[-2]["handle"] == 66
    before_host = next(i for i, r in enumerate(wait) if r["event"] == HOST)
    assert wait[:before_host] == empty[:before_host] and empty[before_host]["event"] == HOST
    # One failed first read adds just that retry, with the same subsequent commands and clocks.
    assert [r for r in retry[:-1] if r["event"] != READ or r["status"] == 0] == empty[:-1]


if __name__ == "__main__":
    with gzip.open(EXPECTED, "rt") as stream:
        archived = [json.loads(line) for line in stream]
    observed = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else archived
    check(observed)
    assert observed == archived
    print("Matched three cold reload paths, six native delays, two UEFI results and both HEALTH waits.")
