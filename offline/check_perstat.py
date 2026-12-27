"""Bind the later host and provider dispatches to their original objects."""

import sys

from check_host_monitors import EXPECTED as MONITORS, LOG, REPLY
from check_host_service import CHILD, COPY, LOOKUP, PAIR, STORES
from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SWITCH, Rows, load_rows, matching, ordered, single

ZERO = MONITORS.with_name("perstat.ndjson.gz")
HIGH = MONITORS.with_name("perstat-high.ndjson.gz")
CONTEXT = "event receive in client context"
TRANSFER = "single descriptor event transfer"
DEVICE = "host extension wait"
BOARD = "discarded late board store"
ACTIVATE = "provider activation request"
OP = "provider task operation completed"
STORE = "discarded PERSTAT store"
READ = "modeled PERSTAT read"
IDLE = "idle clock delivery"
DELIVERY = "resumed client BLACKBOX delivery"


def check(rows: Rows, previous: Rows, high: bool) -> None:
    assert len(matching(rows, RESUME)) == (188 if high else 186)
    client = single(previous, CHILD, name="post_mon")["child"]
    request = single(rows, COPY, task=client, length=268, reply=0)
    response = single(rows, COPY, worker=client, length=268, reply=1)
    pair = single(rows, PAIR, task=request["worker"], client=request["tx"], paired=request["rx"])
    assert response["task"] == pair["task"] and response["rx"] == request["tx"] and response["tx"] == request["rx"]
    sent, returned = matching(rows, STORES)
    for copy, witness in ((request, sent), (response, returned)):
        assert witness["tx"] == copy["tx"] and witness["rx"] == copy["rx"] and witness["count"] == 268
    page = single(rows, "host shared synthetic ASM page", pc=0x1AA18, physical=0xD0000000, offset=3, width=1)
    selector = single(rows, "post monitor selector read", task=client, physical=0x80200070, value=0)
    ordered(rows, request, sent, pair, page, response, returned, selector)
    logger = single(previous, CHILD, name="BB_svcsHost_Task")["child"]
    assert len(matching(rows, LOG, task=logger, handle=207, length=4164)) == 58
    ext = single(previous, LOOKUP, name="IODEXT", handle=178)
    context = single(rows, CONTEXT, client=ext["task"])
    event = single(rows, TRANSFER, task=context["task"], client=context["client"], count=40, receive=context["receive"])
    handoff = single(rows, SWITCH, task=context["task"], handle=110, operation=59, next_task=context["client"])
    wait = single(rows, DEVICE, task=ext["task"], driver=0x200EFA78, target=ext["target"], request=event["request"])
    assert wait["reference"] != ext["reference"]
    board = single(rows, BOARD, task=0x240BC000, pc=0x206CC, physical=0x802F002C, value=0x3381103C)
    for child in matching(rows, ACTIVATE):
        allocated = single(rows, OP, child=child["child"], handle=child["handle"], operation=24, state=4)
        started = single(rows, OP, child=child["child"], handle=child["handle"], operation=54, state=0)
        ordered(rows, allocated, child, started)
    create = single(rows, OP, task=board["task"], handle=310, operation=24, state=4)
    activation = single(rows, ACTIVATE, child=create["child"], entry=0x10AC0, name="PERSTAT logger", priority=63)
    active = single(rows, OP, child=create["child"], handle=310, operation=54, state=0)
    ordered(rows, context, event, handoff, wait, board, create, activation, active)
    for name, total in (("MRFYIRAM", 315), ("NetworkService", 320), ("SNTPService", 321)):
        single(rows, LOOKUP, name=name, task=board["task"], previous_total=total, new_total=total + 1)
    task = create["child"]
    sends = matching(rows, DELIVERY, task=task)
    replies = matching(rows, REPLY, task=task)
    assert len(sends) == len(replies) == 6 + int(high)
    for send, reply in zip(sends, replies, strict=True):
        assert send["handle"] == 324 and send["worker"] == reply["worker"] and send["length"] == 4164
        ordered(rows, send, reply)
    mask = single(rows, STORE, task=task, physical=0x8020007C, pc=0x10C9C, value=0xFBFF)
    sample = single(rows, READ, task=task, physical=0x80200078, pc=0x10CA4, value=0xFFFFFFFF if high else 0)
    ack = single(rows, STORE, task=task, physical=sample["physical"], pc=0x10CA8, value=sample["value"] & 65535)
    end = single(rows, IDLE, task=task, handle=325, operation=153)
    assert end is rows[-1] and end["now"] == end["deadline"] + 1
    ordered(rows, active, replies[5], mask, sample, ack, *sends[6:], *replies[6:], end)


if __name__ == "__main__":
    assert __debug__ and (len(sys.argv) == 1 or len(sys.argv) == 3 and sys.argv[2] in ("zero", "high"))
    prior = load_rows(MONITORS)
    controls = [(COPY, "rx"), (PAIR, "paired"), (STORES, "count"), (LOG, "handle"), (CONTEXT, "receive"),
                (TRANSFER, "count"), (DEVICE, "target"), (BOARD, "value"), (OP, "child"),
                (STORE, "value"), (READ, "value")]
    for high, path in ((False, ZERO), (True, HIGH)):
        log = sys.argv[1] if len(sys.argv) == 3 and high == (sys.argv[2] == "high") else None
        verify(path, "PERSTAT_WAIT", lambda rows: check(rows, prior, high), controls, log)
    low_rows, high_rows = load_rows(ZERO), load_rows(HIGH)
    first = low_rows.index(single(low_rows, READ))
    assert low_rows[:first] == high_rows[:first] and low_rows[-1] == high_rows[-1]
