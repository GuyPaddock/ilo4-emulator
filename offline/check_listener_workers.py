"""Verify listener storage replies, task activation, semaphore waits and callbacks."""

import sys

from check_listener_clock import CLOCK, HANDOFF, LISTENER, REPLY, RESUME, SWITCH
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = CLOCK.with_name("listener-workers.ndjson.gz")
RESULT = "PJFS client reply completed"
RUN = "listener worker activated"
BLOCK = "listener worker blocked"
COPY = "listener buffer copied"
ASYNC = "listener asynchronous transfer"
CALL = "provider callback entry"
RETURN = "provider callback return"
PENDING = "listener send pending"
SELECT = "listener lower priority peer selected"
STOP = "native semaphore wait on unowned object"
CHILDREN = ((253, 0x2573F000), (294, 0x25736000), (235, 0x2572D000), (296, 0x25723000))


def check(rows: Rows) -> None:
    prior = load_rows(CLOCK)[-1]
    assert prior["event"] == HANDOFF and prior["client"] == LISTENER
    assert rows[0]["event"] == RESUME and rows[0]["task"] == prior["selected"]
    assert not any({"before", "after", "payload_hex", "reply_hex", "path", "digest", "sha256"} & r.keys() for r in rows)
    assert not matching(rows, "idle clock delivery") and not matching(rows, "modeled yield clock delivery")
    replies = matching(rows, RESULT, task=LISTENER, worker=prior["selected"])
    assert len(replies) == 7
    split = [r for r in replies if "header" in r]
    assert replies[0] is split[0] and [r["second_bytes"] for r in split] == [1286, 0]
    for r in split:
        assert r["header"] == 0x541FFC and r["first_part"] == 4 and r["second_part"] == 12
        assert (r["header_page"], r["next_page"]) == (0x2574B000, 0x2574A000)
    single(rows, "PJFS command 10 helper return", result=0, error=2)
    copies = matching(rows, COPY)
    assert len(copies) == 2
    for r in copies:
        assert r["physical"] == 0x25553C20 and r["request"] == 0x2575F8C0
        assert r["stores"] == [[0x200B301C, i, 4] for i in range(0, 24, 4)] + [[0x200B3038, 24, 4]]
    chain = [copies[-1]]
    assert len(matching(rows, RUN)) == len(matching(rows, BLOCK)) == len(CHILDREN)
    for depth, (handle, child) in enumerate(CHILDREN, 1):
        entry = 0x198FC
        chain.extend([
            single(rows, "cold startup peer scheduled", handle=handle, task=child,
                   name=f"WebServ_Worker_{depth-1}", entry=entry),
            single(rows, RUN, task=child, handle=handle, priority=128, entry=entry),
            single(rows, SWITCH, task=LISTENER, operation=54, next_task=child, handle=handle, pc=entry),
            single(rows, RESUME, task=child, partition=40, entry=entry),
            single(rows, SWITCH, task=child, priority=128, state=21, operation=153, handle=234, next_task=LISTENER),
            single(rows, BLOCK, task=child, depth=depth, handle=234, semaphore=0x2575FD00, selected=LISTENER),
        ])
    assert len({r["request"] for r in matching(rows, BLOCK)}) == len(CHILDREN)
    first, second = matching(rows, ASYNC, task=LISTENER, handle=316, length=60, physical=0x2556B000)
    assert first["stores"] == 15 and second["stores"] == 0 and first["request"] == second["request"] == 0x25724180
    callback = single(rows, CALL, task=LISTENER, operation=60, handle=316)
    peer = 0x25753000
    chain.extend([
        first, single(rows, "listener immediate transfer", request=first["request"], cursor=0x3CF418),
        callback, single(rows, REPLY, partition=40, handle=315, operation=88, status=0),
        single(rows, RETURN, task=LISTENER, operation=168, pc=callback["resume"], sp=callback["saved_sp"]),
        second, single(rows, PENDING, request=second["request"], receiver=0x26380040, cursor=0x3BEDEC),
        single(rows, SELECT, task=peer, priority=10, entry=0x20324),
        single(rows, SWITCH, task=LISTENER, handle=315, operation=153, state=21, next_task=peer),
        single(rows, STOP, task=LISTENER, handle=315, semaphore=0x25724140, selected=peer),
    ])
    ordered(rows, *chain)
    assert rows[-1] is chain[-1]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESULT, "first_part"), (COPY, "physical"), (RUN, "priority"), (BLOCK, "depth"),
                (ASYNC, "stores"), (PENDING, "cursor"), (SELECT, "entry"), (STOP, "semaphore")]
    verify(EXPECTED, "LISTENER_WORKERS", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
