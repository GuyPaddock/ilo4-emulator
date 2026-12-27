"""Verify hostService queue ordering, reversed records and the resumed power manager."""

import sys

from check_power_host import COPY, EXPECTED as POWER_TRACE, HAND, LOOKUP, OEM, PAYLOAD, POWER, SEND, SHORT
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = POWER_TRACE.with_name("host-replies.ndjson.gz")
HOST = 0x23607000
QUEUED = "hostService queued caller"
SELECTOR = "hostService selector read"
PAIRED = "both iLOService receivers paired"
SWITCH = "native task switch"


def check(rows: Rows, previous: Rows, gpio: dict) -> None:
    initial = single(previous, PAYLOAD, sender=POWER, receiver=HOST)
    clients = matching(previous, LOOKUP, name="hostService")
    queue = matching(rows, QUEUED)
    assert [r["depth"] for r in queue] == [1, 2, 3, 4, 5]
    messages = matching(rows, PAYLOAD)
    assert len(messages) == 10
    requests, replies = [initial, *messages[1::2]], messages[::2]
    assert [r["command"] for r in requests] == [9, 28, 9, 9, 42, 42]
    assert [r["status_words"] for r in replies] == [[0, 7], [0, 0], [0, 7], [0, 7], [0, 0]]
    for i, (client, request) in enumerate(zip(clients, requests, strict=True)):
        assert request["sender"] == client["task"] and request["receiver"] == HOST
        assert request["reference"] == client["reference"] and request["endpoint"] == client["target"]
        assert request["rx"] == initial["rx"] and request["peer"] == initial["peer"]
        assert request["length"] == 4360 and request["stores"] == 1090 and request["split"] == [828, 3532]
        if i:
            caller = queue[i - 1]
            assert caller["task"] == client["task"] and caller["handle"] == client["handle"]
            assert caller["request"] == request["tx"] and caller["server"] == request["peer"]
    for request, reply in zip(requests[:-1], replies, strict=True):
        assert reply["sender"] == HOST and reply["receiver"] == request["sender"]
        assert reply["tx"] == request["rx"] and reply["rx"] == request["tx"]
        assert reply["destination"] == request["source"] + 32
        assert all(request[k] == reply[k] for k in ("peer", "reference", "endpoint"))
        assert reply["length"] == request["capacity"] == 4364 and reply["stores"] == 1091
        assert reply["pages"] == 6 and len(reply["split"]) == 2 and sum(reply["split"]) == 4364
    first, second = matching(rows, SELECTOR)
    assert all(r["physical"] == 0x80200070 and r["value"] == 0 for r in (first, second))
    short = single(rows, SHORT, client=HOST, count=40)
    sent = single(rows, SEND, task=HOST, handle=108, name="iLOEvents", depth=1, request=short["request"])
    ordered(rows, *queue, *messages)
    ordered(rows, requests[4], first, short, replies[4], requests[5], second, sent)
    service = matching(rows, COPY, length=268)
    paired = single(rows, PAIRED, first=service[0]["rx"], second=service[1]["rx"], selected=OEM)
    assert [r["task"] for r in service] == [r["task"] for r in matching(previous, LOOKUP, name="iLOService")]
    oem = single(rows, COPY, worker=OEM, length=144)
    handoff = single(rows, HAND, task=OEM, selected=POWER, client=oem["task"], tx=oem["tx"], rx=oem["rx"])
    resume = single(rows, "partition resumed with verified initial mapping", partition=20, task=POWER)
    switch = single(rows, SWITCH, task=POWER, operation=152, handle=5, state=0)
    found = single(rows, LOOKUP, task=POWER, partition=20, handle=94, name="GpioService",
                   target=gpio["target"], response_word=0)
    ordered(rows, *service, oem, replies[0], sent, paired, handoff, resume, switch, found)
    assert found is rows[-1]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(POWER_TRACE)
    gpio = single(load_rows(EXPECTED.with_name("second-log.ndjson.gz")), LOOKUP, name="GpioService", handle=337)
    controls = [(QUEUED, "depth"), (QUEUED, "request"), (PAYLOAD, "tx"), (PAYLOAD, "stores"),
                (PAYLOAD, "destination"), (SELECTOR, "value"), (SHORT, "count"), (SEND, "depth"),
                (PAIRED, "second"), (HAND, "selected"), (LOOKUP, "target")]
    verify(EXPECTED, "HOST_REPLIES", lambda rows: check(rows, previous, gpio),
           controls, sys.argv[1] if len(sys.argv) == 2 else None)
