"""Check the model-name reply, PJFS sequence and IODPECI wait."""

import struct
import sys

from check_peci_start_trace import SUPERVISOR
from check_peci_clients_trace import (
    ABSENT, COMPLETE, DIRECTORY, EXPECTED as CLIENTS, HEADER, REQUEST, RESPONSE,
    START, SWITCH, Rows, check_files, check_schedule, load_rows, matching, single, verify,
)
from check_peci_start_trace import LOOKUP, STORE

EXPECTED = CLIENTS.with_name("peci-wait.ndjson.gz")
RECEIVED = "xeplat received request"
REPLIED = "xeplat native platform reply copied"
NAME = "HEALTH platform name copied"
WRITE = "PECI request store"
READ = "PECI retained register input"
WAIT = "HEALTH IODPECI wait"


def check(rows: Rows, clients: Rows, start: Rows, *, lengths_only: bool = False) -> None:
    """Verify HEALTH's platform response and subsequent half-second wait.

    Args:
        rows: Platform exchange through native device wait.
        clients: Callers up to the prepared platform request.
        start: Earlier device reference and simulated control register store.
        lengths_only: Check message lengths in sanitized evidence. Fresh runs
            must check the full bytes before discarding them.
    """
    prepared = clients[-1]
    parent = prepared["task"]
    check_schedule(rows, parent, 21, pending=True)
    sent = single(rows, RECEIVED, task=parent, request=prepared["request"], queue_depth=0)
    reply = single(rows, REPLIED, task=parent, request=sent["request"], receiver=sent["receiver"])
    single(rows, SWITCH, task=parent, handle=prepared["handle"], next_task=reply["worker"], state=21)
    single(rows, SWITCH, task=reply["worker"], next_task=parent, pc=reply["resume"])
    runnable = single(rows, "cold HEALTH made runnable after native platform reply", task=parent,
                      request=sent["request"], worker=reply["worker"], resume=reply["resume"])
    copied = single(rows, NAME, task=parent, pc=0x7DCB8)
    assert copied["offsets"] == [0, *range(8, 40, 4)] and copied["source"] + 40 <= copied["destination"]
    if lengths_only:
        assert (sent["payload_bytes"], reply["reply_bytes"], copied["payload_bytes"]) == (12, 40, 32)
        assert "payload_hex" not in sent and "reply_hex" not in reply and "payload" not in copied
    else:
        assert sent["payload_hex"] == struct.pack("<3I", *prepared["fields"]).hex()
        assert bytes.fromhex(copied["payload"]) == b"ProLiant Gen9".ljust(32, b"\0")
        assert reply["reply_hex"] == "00" * 8 + copied["payload"]

    opened, written, closed = (8, 1, 0, 0, 0), (13, 280, 0, 0, 0), (9, 0, 0, 0, 0)
    check_files(rows, parent, matching(clients, HEADER)[0]["worker"],
                [DIRECTORY, ABSENT, opened, written, closed, DIRECTORY, opened, written, closed])

    control = single(start, STORE, physical=0x8000040C)
    read = single(rows, READ, task=parent, pc=0x5ABA4, physical=control["physical"], value=control["value"])
    writes = matching(rows, WRITE)
    expected = [(0x5AB9C, 0x404, 4, 0xFFFFFFFF), (0x5ABBC, 0x580, 1, 0)]
    expected.extend((0x5ABEC, 0x500 + i, 1, b) for i, b in enumerate(bytes.fromhex("a5000501000100000042")))
    expected.append((0x5AC64, 0x400, 4, 0x10A3001))
    for record, (pc, offset, width, value) in zip(writes, expected, strict=True):
        assert (record["task"], record["pc"], record["physical"], record["width"], record["value"]) == (
            parent, pc, 0x80000000 + offset, width, value)

    device = single(start, LOOKUP, name="IODPECI")
    wait = single(rows, WAIT, task=parent, original=device["reference"], target=device["target"])
    assert len({wait[k] for k in ("original", "reference", "target", "node", "timer", "pending")}) == 6
    assert wait["deadline"] - wait["now"] == 1 << 31
    assert wait["node"] == prepared["request"]
    device_call = single(rows, SUPERVISOR, partition=8, handle=device["handle"], operation=188, status=0)
    initial = single(rows, SUPERVISOR, handle=191, operation=153, status=225)
    arm = single(rows, SUPERVISOR, handle=66, operation=70, status=0)
    post = single(rows, SUPERVISOR, handle=190, operation=59, status=0, r3=66)
    switch = single(rows, SWITCH, task=parent, handle=191, operation=153, priority=190,
                    next_task=wait["selected"], state=21)
    assert rows[-1] is wait
    order = [sent, reply, runnable, copied, matching(rows, REQUEST)[0], matching(rows, COMPLETE)[-1],
             writes[0], read, writes[-2], device_call, writes[-1], initial, arm, post, switch, wait]
    positions = {id(r): i for i, r in enumerate(rows)}
    indexes = [positions[id(r)] for r in order]
    assert indexes == sorted(indexes)


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    start, clients = load_rows(START), load_rows(CLIENTS)
    controls = [(RECEIVED, "request"), (REPLIED, "worker"), (NAME, "pc"), (REQUEST, "descriptor"),
                (HEADER, "client"), (RESPONSE, "fourth"), (COMPLETE, "second_bytes"), (READ, "value"),
                (WRITE, "physical"), (WRITE, "width"), (WRITE, "value"), (WAIT, "deadline"),
                (WAIT, "target"), (WAIT, "selected"), (WAIT, "original"), (WAIT, "node")]
    verify(EXPECTED, "PECI_WAIT", lambda rows: check(rows, clients, start), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
