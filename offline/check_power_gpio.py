"""Join both queued iLOService workers and the GPIO exchanges to the previous turn."""

import sys

from check_host_replies import EXPECTED as PREVIOUS
from check_peci_clients_trace import verify
from check_power_host import COPY, LOOKUP, PAYLOAD, POWER
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PREVIOUS.with_name("power-gpio.ndjson.gz")
GPIO = 0x23240000
USB = 0x234B9000
NEXT = 0x22610000
FIRST = "native semaphore wait on unowned object"
SECOND = "second iLOService worker waiting"
COUNT = "iLOService consumed semaphore count"
REPOST = "iLOService semaphore receive"
MESSAGE = "power manager GPIO payload"
QUEUED = "GPIO caller queued"
READ = "modeled USB byte"
STORE = "discarded USB register store"
WRITE = "discarded GPIO board store"


def check(rows: Rows, previous: Rows) -> None:
    head = single(rows, FIRST, task=0x2408D000, handle=233)
    second = single(rows, SECOND, task=head["selected"], first=head["task"], head=head["request"],
                    count=0xFFFFFFFE, handle=233, semaphore=head["semaphore"])
    consumed = single(rows, COUNT, task=0x240A6000, ready=57, before=1, after=0)
    repost = single(rows, REPOST, task=consumed["task"], handle=59, ready=57, record=consumed["record"])
    outstanding = matching(previous, PAYLOAD)[-1]
    assert outstanding["command"] == 42
    response = single(rows, PAYLOAD, sender=outstanding["receiver"], receiver=outstanding["sender"],
                      tx=outstanding["rx"], rx=outstanding["tx"], reference=outstanding["reference"],
                      endpoint=outstanding["endpoint"], peer=outstanding["peer"], length=outstanding["capacity"],
                      pages=6, stores=1091, split=[1368, 2996], status_words=[0, 0])
    returns = []
    for call in matching(previous, COPY):
        returns.append(single(rows, COPY, task=call["worker"], worker=call["task"], reply=1,
                              rx=call["tx"], tx=call["rx"], length=272 if call["length"] == 144 else 268))
    assert len(returns) == 3
    ordered(rows, head, second, response, returns[0], consumed, returns[1], repost, returns[2])
    request = single(rows, COPY, task=POWER, worker=GPIO, length=12, reply=0)
    payload = single(rows, MESSAGE, task=POWER, tx=request["tx"], payload="e10b00490000000000000000")
    service = single(previous, LOOKUP, task=POWER, name="GpioService", handle=94)
    queued = single(rows, QUEUED, task=NEXT, endpoint=service["target"], depth=1)
    sample = single(rows, READ, task=USB, value=0, pc=0x195B0, physical=0x800000DE)
    stores = matching(rows, STORE, task=USB)
    assert [(r["pc"], r["physical"], r["width"], r["value"]) for r in stores] == [
        (0x195C0, 0x800000DE, 1, 64), (0x19014, 0x80400010, 2, 138), (0x19014, 0x80400012, 2, 138)]
    notice = single(rows, "native USB startup notice delivered", task=USB, words=24)
    first = single(rows, WRITE, task=GPIO, pc=0x10B1C, physical=0xD1000049, width=1, value=0)
    reply = single(rows, COPY, task=GPIO, worker=POWER, length=515, reply=1, rx=request["tx"], tx=request["rx"])
    followup = single(rows, COPY, task=NEXT, worker=GPIO, length=12, tx=queued["request"], reply=0)
    other = single(rows, WRITE, task=GPIO, pc=0x10B1C, physical=0xD100002E, width=1, value=128)
    done = single(rows, COPY, task=GPIO, worker=NEXT, length=515, reply=1, tx=followup["rx"], rx=followup["tx"])
    ordered(rows, returns[2], request, payload, queued, sample, *stores, notice, first, reply, followup, other, done)
    assert rows[-1]["event"] == "native task switch" and rows[-1]["task"] == GPIO


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    controls = [(FIRST, "request"), (SECOND, "count"), (COUNT, "before"), (REPOST, "record"),
                (PAYLOAD, "tx"), (PAYLOAD, "receiver"), (COPY, "rx"),
                (MESSAGE, "tx"), (QUEUED, "request"), (READ, "value"), (STORE, "physical"), (WRITE, "value")]
    verify(EXPECTED, "POWER_GPIO", lambda rows: check(rows, previous),
           controls, sys.argv[1] if len(sys.argv) == 2 else None)
