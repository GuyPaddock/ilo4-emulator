"""Join the scheduled log writer to its earlier shared pages and the new request."""

import sys

from check_peci_clients_trace import verify
from check_smif_trace import EXPECTED as FIRST
from check_thermal_workers_trace import LOOKUP, RESUME, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = FIRST.with_name("second-log.ndjson.gz")
CLIENT = 0x240BC000
LOGGER = 0x240AC000
QUEUED = "provider client send"
DELIVERY = "LogService request delivered"
RECORD = "second log record submitted"
PUBLISH = "second log queue publish"
CONSUME = "second log queue consume"
OP = "provider task operation completed"
ACTIVATE = "provider activation request"
TRANSFER = "single descriptor event transfer"
REPLY = "LogService reply delivered"
COPY = "native single-page service copy"
LATCH = "GPIO modeled latch change"
CHILD = 0x2407C000
GPIO = 0x23240000


def check_pages(rows: Rows, first: Rows, record: dict) -> None:
    initial = {r["name"]: r for r in matching(first, "log queue publish")}
    clients = {r["name"]: r for r in matching(first, "log queue consume")}
    writes = matching(rows, PUBLISH)
    assert len(initial) == len(writes) == 6
    ordered(rows, record, *writes)
    for prior, write in zip(initial.values(), writes, strict=True):
        name = prior["name"]
        assert all(write[key] == prior[key] for key in (
            "name", "task", "partition", "physical", "source", "view", "local", "pc"))
        assert write["task"] == LOGGER and write["slot"] == 584
        assert write["stages"] == [138] and write["stores"] == 140
        assert write["before"] == clients.get(name, prior)["after"]
        assert len({write["before"], write["prepared"], write["after"]}) == 3
        assert write["payload"] == record["sha256"]

    readers = matching(rows, CONSUME)
    assert len(readers) == 2
    ordered(rows, *writes, *readers)
    for read, write in zip(readers, writes[2:4], strict=True):
        prior = clients[write["name"]]
        assert all(read[key] == prior[key] for key in (
            "name", "task", "physical", "source", "view", "local", "pc", "partition"))
        assert read["before"] == write["after"] and read["after"] != read["before"]
        assert read["slot"] == 584 and read["payload"] == record["sha256"]
        assert read["stages"] == [1] and read["stores"] == 2


def check_child(rows: Rows, reply: dict) -> None:
    allocated = single(rows, OP, child=CHILD, task=CLIENT, handle=330, operation=24, state=4)
    activation = single(rows, ACTIVATE, child=CHILD, task=CLIENT, handle=330, name="IP->ROM",
                        entry=0x1F88C, priority=10)
    active = single(rows, OP, child=CHILD, task=CLIENT, handle=330, operation=54, state=0)
    config = single(rows, "svcsILO filesystem request", task=CLIENT, command=8, path="i:/vol0/cfg/ilo.bin")
    missing = single(rows, "partition 25 filesystem reply prepared", command=8, first=0xFFFFFFFF,
                     second=0xFFFFFFFF, third=2)
    switch = single(rows, SWITCH, task=CLIENT, next_task=CHILD, pc=activation["entry"], handle=113)
    lookup = single(rows, LOOKUP, task=CHILD, name="GpioService", handle=337, response_word=0,
                    previous_total=336, new_total=337)
    send = single(rows, COPY, task=CHILD, worker=GPIO, length=12, reply=0)
    packet = single(rows, "IP to ROM GPIO request", task=CHILD, payload="e10d00000020000004000000")
    enter = single(rows, SWITCH, task=CHILD, priority=10, handle=lookup["handle"], next_task=GPIO)
    latch = single(rows, LATCH, task=GPIO, physical=0xD1000004, previous=128, value=160)
    received = single(rows, COPY, task=GPIO, worker=CHILD, length=515, reply=1, tx=send["rx"], rx=send["tx"])
    resume = single(rows, SWITCH, task=GPIO, next_task=CHILD, handle=1, operation=56)
    event = single(rows, QUEUED, name="iLOEvents", task=CHILD, peer=activation["priority"], depth=2, handle=113)
    end = single(rows, "idle clock delivery", task=CHILD, handle=113, operation=152)
    assert end is rows[-1]
    ordered(rows, reply, allocated, activation, active, config, missing, switch, lookup, send,
            packet, enter, latch, received, resume, event, end)


def check(rows: Rows, first: Rows) -> None:
    host = single(rows, QUEUED, task=0x235FB000, name="iLOEvents", handle=217, worker=0x240B1000)
    assert host["depth"] > 0 and host["peer"] == 127
    lookup = single(rows, LOOKUP, task=CLIENT, name="LogService", handle=329,
                    previous_total=328, new_total=329, response_word=0)
    request = single(rows, DELIVERY, sender=CLIENT, receiver=LOGGER, length=280, pages=2)
    switch = single(rows, SWITCH, task=CLIENT, next_task=LOGGER, handle=329, operation=152, state=21)
    start = matching(rows, RESUME, task=LOGGER)[0]
    record = single(rows, RECORD, task=LOGGER, length=32, pointer=500372)
    payload = single(rows, "PJFS request payload captured", task=LOGGER,
                     descriptor=record["descriptor"], size=32, first=32)
    ordered(rows, host, lookup, request, switch, start, record, payload)
    check_pages(rows, first, record)
    queued = single(rows, QUEUED, task=LOGGER, handle=113, name="iLOEvents", depth=1)
    sent = single(rows, TRANSFER, task=queued["worker"], request=queued["request"], client=LOGGER, count=40)
    reply = single(rows, REPLY, sender=LOGGER, receiver=CLIENT, tx=request["rx"], rx=request["tx"],
                   length=280, pages=2)
    ordered(rows, matching(rows, PUBLISH)[-1], queued, *matching(rows, CONSUME), sent, reply)
    check_child(rows, reply)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    first, = [r["events"] for r in load_rows(FIRST) if r["sample"] == 0]
    controls = [(QUEUED, "handle"), (LOOKUP, "new_total"), (DELIVERY, "length"),
                (RECORD, "pointer"), (PUBLISH, "physical"), (PUBLISH, "source"),
                (PUBLISH, "slot"), (PUBLISH, "stores"), (CONSUME, "view"), (TRANSFER, "count"),
                (REPLY, "tx"), (ACTIVATE, "priority"), (COPY, "rx"), (LATCH, "value")]
    verify(EXPECTED, "SECOND_LOG", lambda rows: check(rows, first), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
