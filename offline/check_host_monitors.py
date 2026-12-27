"""Follow host requests, monitor startup and self-suspension across native switches."""

import sys

from check_host_service import CHILD, CLIENT, COPY, EXPECTED as PREVIOUS, LOOKUP, PAIR, STORES, WAIT
from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = PREVIOUS.with_name("host-monitors.ndjson.gz")
LOG = "host monitor BLACKBOX delivery"
REPLY = "resumed client BLACKBOX reply"
PREEMPT = "host monitor preempted parent"
BLOCK = "native semaphore wait on unowned object"
SELECTOR = "host discovery selector read"
SUSPEND = "native peer suspended itself"


def check_exchanges(rows: Rows, previous: Rows, host: int, power: int) -> None:
    """Relate each host transfer to both the posted receive and the actual worker."""
    pair = single(previous, PAIR)
    wait = single(previous, WAIT)
    stores = matching(rows, STORES)
    copies = matching(rows, COPY, length=268)
    assert len(copies) == len(stores) == 10
    for i, (current, joined) in enumerate(zip(matching(rows, PAIR), matching(rows, WAIT), strict=True)):
        assert current["paired"] == pair["queued"] and current["queued"] == pair["paired"]
        assert current["endpoint"] == pair["endpoint"] and current["client"] == pair["client"]
        assert current["task"] == pair["task"]
        assert joined["task"] == wait["first"] and joined["first"] == wait["task"]
        assert joined["request"] == wait["head"] and joined["head"] == wait["request"]
        assert joined["semaphore"] == wait["semaphore"] and joined["handle"] == 233
        assert current["selected"] == (power if i < 3 else joined["task"])
        request, reply = copies[2*i:2*i+2]
        sent, returned = stores[2*i:2*i+2]
        for direction, (copy, writes) in enumerate(((request, sent), (reply, returned))):
            sender, receiver = (pair["task"], host) if direction else (host, pair["task"])
            assert copy["task"] == writes["sender"] == sender
            assert copy["worker"] == writes["receiver"] == receiver
            assert copy["tx"] == writes["tx"] == current["paired" if direction else "client"]
            assert copy["rx"] == writes["rx"] == current["client" if direction else "paired"]
            assert copy["reply"] == direction and copy["declared"] == writes["count"] == 4 * writes["words"] == 268
        ordered(rows, request, sent, current, joined, reply, returned)
        pair, wait = current, joined
    assert len(matching(rows, PAIR)) == 5


def check(rows: Rows, previous: Rows, client: dict) -> None:
    host = client["task"]
    power = single(previous, CHILD, name="p84_pwr_mon")["child"]
    assert len(matching(rows, RESUME)) == 64
    check_exchanges(rows, previous, host, power)
    log = single(rows, LOOKUP, name="BLACKBOX", task=power, handle=156, response_word=0)
    logs = matching(rows, LOG)
    replies = matching(rows, REPLY)
    assert [r["count"] for r in replies] == [8, 4, 4, 4, 4]
    for send, result in zip(logs, replies, strict=True):
        assert send["handle"] == log["handle"] and send["length"] == 4164
        assert send["task"] == result["task"] == power and send["worker"] == result["worker"]
        ordered(rows, log, send, result)
    rom = single(rows, LOOKUP, name="romchf_service", task=0x240A9000, handle=279, response_word=0)
    requests = matching(rows, COPY, length=20)
    responses = matching(rows, COPY, length=280)
    assert len(requests) == len(responses) == 3
    for request, response in zip(requests, responses, strict=True):
        assert request["task"] == response["worker"] == rom["task"]
        assert request["worker"] == response["task"]
        assert request["tx"] == response["rx"] and request["rx"] == response["tx"]
        ordered(rows, rom, request, response)
    start = single(rows, PREEMPT, parent=host, handle=169, child=0x23603000, priority=190, entry=0x19DD4)
    monitor = start["child"]
    switch = single(rows, SWITCH, task=host, handle=169, operation=54, next_task=monitor, state=0)
    brake = single(rows, CHILD, parent=monitor, name="eBrake", priority=190, handle=176)
    ext = single(rows, LOOKUP, task=monitor, name="IODEXT", handle=178)
    other = single(rows, LOOKUP, task=brake["child"], name="IODEXT", handle=179, target=ext["target"])
    assert other["reference"] != ext["reference"]
    bus = single(rows, LOOKUP, task=monitor, name="IODEXPBUS", handle=180)
    blocked = single(rows, BLOCK, task=brake["child"], handle=171, selected=monitor)
    ordered(rows, switch, start, brake, ext, other, bus, blocked)
    last = blocked
    for name, handle, slot in (("SMSCInterrupt", 181, 212), ("CarbArb", 183, 213)):
        registered = single(rows, f"host {name} semaphore registered", task=monitor, offer=handle,
                            directory_slot=slot, status=0)
        assert registered["cursor"] == registered["descriptor"] + 32
        found = single(rows, LOOKUP, task=monitor, name=name, handle=handle + 1,
                       target=registered["broker_record"], response_word=0)
        ordered(rows, last, registered, found)
        last = found
    post = single(rows, CHILD, parent=host, name="post_mon", handle=189)
    discover = single(rows, CHILD, parent=host, name="device_discovery_monitor", handle=202)
    lookup = single(rows, LOOKUP, task=post["child"], name="iLOService", handle=206, target=client["target"])
    read = single(rows, SELECTOR, task=discover["child"], pc=0x23340, physical=0x80200070, value=0)
    suspended = single(rows, SWITCH, task=host, operation=98, state=5, next_task=post["child"])
    end = single(rows, SUSPEND, task=host, selected=post["child"])
    assert end is rows[-1]
    ordered(rows, last, post, discover, lookup, read, suspended, end)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    client = load_rows(CLIENT)[-1]
    controls = [(COPY, "rx"), (PAIR, "queued"), (WAIT, "head"), (STORES, "words"), (LOG, "length"),
                (REPLY, "count"), (PREEMPT, "priority"), (BLOCK, "selected"), (SELECTOR, "physical"),
                (SELECTOR, "value"), (SUSPEND, "selected"), ("host SMSCInterrupt semaphore registered", "offer"),
                ("host CarbArb semaphore registered", "broker_record")]
    verify(EXPECTED, "HOST_MONITORS", lambda rows: check(rows, previous, client), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
