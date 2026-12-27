"""Join scheduled USB activation and the second power manager GPIO exchange."""

import sys

from check_host_replies import HOST, PAYLOAD
from check_peci_clients_trace import verify
from check_power_gpio import COPY, EXPECTED as PRIOR, GPIO, LOOKUP, MESSAGE, POWER, USB, WRITE
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("uhci-power.ndjson.gz")
SWITCH = "native task switch"
PAIR = "iLOService paired and queued receives"
ACTIVATE = "provider activation request"
SELECT = "USB child selected"
READ = "modeled UHCI read"
STORE = "discarded UHCI store"
INTERRUPT = "UHC interrupt wait"
REGION = "EXROM volatile copy"
SAMPLE = "modeled EXROM read"
CONTROL = "discarded EXROM store"
WAIT = 0x234A1000
IRQ = 0x2349F000
ROM = 0x23670000


def activation(rows, handle, child, name, entry, priority):
    request = single(rows, ACTIVATE, task=USB, child=child, handle=handle, name=name,
                     entry=entry, priority=priority, state=4)
    assert request["bottom"] < request["sp"] == request["top"] & ~7
    switch = single(rows, SWITCH, task=USB, handle=handle, operation=54, state=0,
                    next_task=child, pc=entry, sp=request["sp"])
    selected = single(rows, SELECT, task=USB, child=child, handle=handle, entry=entry, priority=priority)
    resumed = single(rows, "partition resumed with verified initial mapping", task=child, partition=15, entry=entry)
    return request, switch, selected, resumed


def check(rows: Rows, prior: Rows) -> None:
    client = prior[-1]["next_task"]
    found = single(prior, LOOKUP, task=client, name="hostService", handle=143)
    host = single(rows, PAYLOAD, sender=client, receiver=HOST, command=28, reference=found["reference"],
                  endpoint=found["target"], stores=1090, length=4360, split=[828, 3532])
    returned = single(rows, PAYLOAD, sender=HOST, receiver=client, tx=host["rx"], rx=host["tx"],
                      reference=host["reference"], endpoint=host["endpoint"], length=4364,
                      stores=1091, split=[1400, 2964])
    call = single(prior, COPY, task=0x2384A000, length=268, reply=0)
    pair = single(rows, PAIR, selected=USB, client=call["tx"], paired=call["rx"])
    power = activation(rows, 155, WAIT, "UHCI Wait Power Events", 0x17848, 190)
    accesses = [row for row in rows if row["event"] in (READ, STORE)]
    assert [(r["event"], r["pc"], r["physical"], r["value"]) for r in accesses] == [
        (STORE, 0x178D0, 0x80400022, 0x60C1), (READ, 0x178D8, 0x80400020, 0),
        (STORE, 0x178E4, 0x80400028, 0), (READ, 0x17494, 0x80400000, 0)]
    assert all(r["task"] == WAIT and r["width"] == 2 for r in accesses)
    shared = single(rows, "client shares provider reference", task=WAIT, original_task=USB, name="iLOEvents")
    send = single(rows, "provider client send", task=WAIT, name="iLOEvents", server=shared["server"],
                  handle=shared["handle"], depth=2)
    switch = single(rows, SWITCH, task=WAIT, priority=190, state=21, operation=152, handle=70, next_task=USB)
    ordered(rows, host, pair, *power, *accesses, shared, switch, send)

    region = single(rows, LOOKUP, task=ROM, name="MREXROM", response_word=0, handle=52)
    previous = single(prior, COPY, worker=POWER, task=GPIO, length=515)
    request = single(rows, COPY, task=POWER, worker=GPIO, tx=previous["rx"], rx=previous["tx"], length=12)
    payload = single(rows, MESSAGE, task=POWER, tx=request["tx"], payload="e10b004a0000000000000000")
    interrupt = activation(rows, 174, IRQ, "UHC Interrupt", 0x17750, 200)
    blocked = single(rows, SWITCH, task=IRQ, state=21, priority=200, operation=153, handle=187, next_task=USB)
    device = single(rows, INTERRUPT, task=IRQ, selected=USB, driver=0x200F4188)
    ordered(rows, send, region, request, payload, returned, *interrupt, blocked, device)
    first, second = matching(rows, SAMPLE)
    assert [(r["physical"], r["pc"]) for r in (first, second)] == [(0x80200054, 0x10194), (0x80200070, 0x11E20)]
    assert all(r["task"] == ROM and r["width"] == 4 and r["value"] == 0 for r in (first, second))
    transfer = single(rows, REGION, task=ROM, target=region["target"], source=0x24004, destination=0x67FB0000,
                      pages=16, length=65024, stores=16256)
    result = single(rows, "initial task supervisor reply", partition=18, handle=52, operation=14, status=0)
    control = single(rows, CONTROL, task=ROM, pc=0x104B0, physical=0x80200054, width=4, value=0x07FB0085)
    timer = single(rows, "native peer timer wait", task=ROM, handle=47, remaining_q32=10 << 32)
    store = single(rows, WRITE, task=GPIO, pc=0x10B1C, physical=0xD100004A, width=1, value=0)
    reply = single(rows, COPY, task=GPIO, worker=POWER, length=515, reply=1, tx=request["rx"], rx=request["tx"])
    ordered(rows, device, first, second, transfer, result, control, timer, store, reply)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(PRIOR)
    controls = [(PAYLOAD, "reference"), (PAIR, "client"), (ACTIVATE, "sp"), (SELECT, "priority"),
                (STORE, "value"), (READ, "physical"), (LOOKUP, "target"), (MESSAGE, "tx"),
                (INTERRUPT, "driver"), (SAMPLE, "value"), (REGION, "length"), (REGION, "stores"),
                (REGION, "target"), (CONTROL, "physical"), (WRITE, "value"), (COPY, "rx")]
    verify(EXPECTED, "UHCI_POWER", lambda rows: check(rows, prior), controls, sys.argv[1] if len(sys.argv) == 2 else None)
