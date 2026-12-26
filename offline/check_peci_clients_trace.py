"""Follow both PECI children and the parent through native service dispatches."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_gpio_queue_trace import COPY
from check_peci_start_trace import (
    CALL, ENTER, EXPECTED as START, FRAME, IDENTITY, LOOKUP, RESUME, Rows,
    SWITCH, load_rows, matching, single,
)

EXPECTED = START.with_name("peci-clients.ndjson.gz")
PREPARED = "HEALTH xeplat request prepared"
PAIRED = "PECI ROM request paired"
DELIVERED = "PECI ROM request delivered"
REPLY = "PECI ROM reply paired"
RESULT = "PECI ROM call returned"
QUEUED = "PECI BLACKBOX request queued"
TIMER = "native peer timer wait"
REQUEST = "partition 8 filesystem request"
HEADER = "partition 8 filesystem header and path delivered"
RESPONSE = "partition 8 filesystem reply prepared"
COMPLETE = "PJFS client reply completed"
DIRECTORY = (18, 0, 0, 0, 28)
ABSENT = (8, 0xFFFFFFFF, 0xFFFFFFFF, 2, 0)


def check_schedule(rows: Rows, current: int, count: int, pending: bool = False) -> None:
    """A worker may resume again without a switch after completing a reply."""
    selected = None
    switches = 0
    for row in rows:
        if row["event"] == RESUME:
            if selected is not None:
                assert (row["task"], row["entry"]) == selected
                current, selected = row["task"], None
            assert row["task"] == current
        elif row["event"] == SWITCH:
            assert selected is None and row["task"] == current
            selected = row["next_task"], row["pc"]
            switches += 1
    assert switches == count and (selected is not None) == pending


def check_files(rows: Rows, parent: int, worker: int, replies: list[tuple]) -> None:
    positions = {id(r): i for i, r in enumerate(rows)}
    last = -1
    groups = [matching(rows, event) for event in (REQUEST, HEADER, RESPONSE, COMPLETE)]
    for req, sent, result, done, expected in zip(*groups, replies, strict=True):
        for record in (req, sent, result, done):
            assert positions[id(record)] > last
            last = positions[id(record)]
        assert parent == req["task"] == sent["client"] == done["task"]
        assert worker == sent["worker"] == result["task"] == done["worker"]
        assert req["descriptor"] == sent["descriptor"] and sent["header_bytes"] == 72
        assert req["command"] == result["command"] == expected[0]
        path = {18: "i:/vol0/cfg", 8: "i:/vol0/cfg/cpu.bin"}.get(expected[0], "")
        assert req["path"] == path and sent["path_bytes"] == (len(path) + 1 if path else 0)
        assert tuple(result[k] for k in ("first", "second", "third", "fourth")) == expected[1:]
        assert done["status"] == 0 and done["first_bytes"] == 16
        assert done["second_bytes"] == req["reply_capacity"] == expected[-1]


def check(rows: Rows, start: Rows) -> None:
    feeder = start[-1]
    parent, child = feeder["parent"], feeder["child"]
    lookup = single(start, LOOKUP, name="romchf_service")
    monitor = lookup["task"]
    check_schedule(rows, parent, 10)
    check_files(rows, parent, matching(rows, HEADER)[0]["worker"], [DIRECTORY, ABSENT])
    paired = single(rows, PAIRED, task=monitor, handle=lookup["handle"])
    assert bytes.fromhex(paired["payload"]) == bytes([21]) + bytes(19)
    delivered = single(rows, DELIVERED, task=monitor, request=paired["request"], receive=paired["receive"])
    assert delivered["source_cursor"] == paired["caller"] + 32
    assert delivered["target_cursor"] == paired["destination"] + 32
    response = single(rows, REPLY, task=paired["worker"], client=monitor, destination=delivered["source_cursor"])
    assert response["fields"] == [21, 0, 0xFFFFFFFF]
    send, reply = matching(rows, COPY)
    for transfer, returning, length, declared in ((send, False, 20, 20), (reply, True, 280, 276)):
        assert transfer["reply"] == returning and transfer["advance"] == (16 if returning else 32)
        assert (transfer["length"], transfer["declared"]) == (length, declared)
        for keys, fields in ((("tx", "rx"), ("request", "receive")), (("task", "worker"), ("task", "worker"))):
            assert tuple(transfer[k] for k in keys) == tuple(paired[k] for k in (fields[::-1] if returning else fields))
    result = single(rows, RESULT, task=monitor, output=response["output"], transport=0, status=response["fields"][2])
    retry = single(rows, "PECI monitor retry call", task=monitor, seconds=5, pc=0x2E4F0)
    timer = single(rows, TIMER, task=monitor, remaining_q32=5 << 32)
    single(rows, SWITCH, handle=timer["handle"], operation=153, task=monitor, next_task=child, state=21)
    entered, frame, call = (single(rows, name) for name in (ENTER, FRAME, CALL))
    for key in IDENTITY:
        assert feeder[key] == entered[key] == frame[key] == call[key]
    switch = single(rows, SWITCH, task=monitor, handle=lookup["handle"], next_task=child, operation=152)
    assert entered["pc"] == switch["pc"] == feeder["entry"] and entered["sp"] == switch["sp"]
    assert frame["pc"] == entered["pc"] + 16 and frame["sp"] == entered["sp"] - 32 == call["sp"]
    assert (call["pc"], call["lr"]) == (0x8A868, 0x2F40C)
    binding = single(rows, LOOKUP, name="BLACKBOX", task=child, response_word=0)
    returned = single(rows, "PECI BLACKBOX lookup returned", task=child, result=0, name=0x8A944)
    single(rows, SWITCH, task=child, handle=binding["handle"], operation=152, state=21)
    queued = single(rows, QUEUED, task=child, endpoint=binding["target"], slot=binding["reference"])
    assert len({queued[k] for k in ("root", "request", "server", "endpoint")}) == 4
    end = single(rows, PREPARED, task=parent, operation=152, handle=76)
    assert rows[-1] is end and end["fields"][0] == 4
    order = [paired, send, switch, delivered, entered, frame, call, binding, response, reply, returned,
             result, retry, timer, queued, matching(rows, COMPLETE)[-1], end]
    assert [rows.index(r) for r in order] == sorted(rows.index(r) for r in order)


def verify(path: Path, label: str, check_rows, changes: list[tuple], log: str | None) -> None:
    assert __debug__
    rows = expected = load_rows(path)
    if log:
        with Path(log).open() as stream:
            rows, = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith(label + " ")]
    check_rows(rows)
    for event, key in changes:
        altered = deepcopy(rows)
        matching(altered, event)[0][key] ^= 1
        try:
            check_rows(altered)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    assert rows == expected
    print(f"Matched {label} with {len(rows)} events and {len(changes)} negative controls.")


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    prior = load_rows(START)
    controls = [(SWITCH, "pc"), (REQUEST, "descriptor"), (HEADER, "worker"), (RESPONSE, "third"),
                (COMPLETE, "status"), (PAIRED, "request"), (COPY, "advance"), (REPLY, "destination"),
                (ENTER, "sp"), (FRAME, "sp"), (CALL, "lr"), (RESULT, "status"), (RESULT, "transport"),
                (TIMER, "remaining_q32"), (QUEUED, "endpoint"), (PREPARED, "handle")]
    verify(EXPECTED, "PECI_CLIENTS", lambda rows: check(rows, prior), controls, sys.argv[1] if len(sys.argv) == 2 else None)
