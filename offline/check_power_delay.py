"""Compare independently recorded fan and power timer deadlines on the replay clock."""

import sys

from check_fan_deadline import pending_wait, remaining
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, ordered, single
from check_uhci_trace import (COPY, EXPECTED as PRIOR, GPIO, LOOKUP, MESSAGE, PAIR, POWER,
                              SWITCH, USB, WRITE, activation)

EXPECTED = PRIOR.with_name("power-delay.ndjson.gz")
WALKER = 0x2349D000
READ = "modeled walker read"
STORE = "discarded walker store"
DEVICE = "UHC walker wait"
ARM = "power delay argument"
WAIT = "native peer timer wait"


def check(rows: Rows, prior: Rows, fan_deadline: int, last_clock: int) -> None:
    client = prior[-1]["next_task"]
    lookup = single(rows, LOOKUP, task=client, name="GpioService", handle=144, response_word=0)
    child = activation(rows, 192, WALKER, "UHCI List Walker ", 0x17D88, 202)
    board = single(rows, READ, task=WALKER, pc=0x17DEC, physical=0xC00000A0, width=4, value=0)
    stores = [single(rows, STORE, task=WALKER, pc=pc, physical=0x80400028, width=2, value=value)
              for pc, value in [(0x17DFC, 0), (0x17E08, 1), (0x17E14, 128), (0x17E20, 0)]]
    sample = single(rows, READ, task=WALKER, pc=0x17E28, physical=0x80400028, width=4, value=0)
    blocked = single(rows, SWITCH, task=WALKER, operation=153, handle=205, priority=202, next_task=USB, state=21)
    device = single(rows, DEVICE, task=WALKER, selected=USB, driver=0x200F430C)
    short = single(rows, WAIT, task=USB, handle=61, remaining_q32=4294967)
    ordered(rows, lookup, *child, board, *stores, sample, blocked, device, short)

    earlier = single(prior, COPY, task=GPIO, worker=POWER, reply=1)
    request = single(rows, COPY, task=POWER, worker=GPIO, tx=earlier["rx"], rx=earlier["tx"], length=12)
    payload = single(rows, MESSAGE, task=POWER, tx=request["tx"], payload="e10b004b0000000000000000")
    store = single(rows, WRITE, task=GPIO, physical=0xD100004B, width=1, value=0)
    reply = single(rows, COPY, task=GPIO, worker=POWER, tx=request["rx"], rx=request["tx"], length=515)
    other = single(rows, COPY, task=client, worker=GPIO, length=12, reply=0)
    previous = single(prior, PAIR)
    paired = single(rows, PAIR, selected=POWER, client=previous["client"],
                    paired=previous["queued"], queued=previous["paired"])
    arm = single(rows, ARM, task=POWER, handle=47, packet=0xBEE40, now=last_clock, duration=0x7FFFFFFF)
    armed = single(rows, "initial task supervisor reply", partition=20, operation=70, handle=47,
                   status=0, r3=arm["packet"])
    switch = single(rows, SWITCH, task=POWER, handle=47, operation=153, state=21)
    wait = single(rows, WAIT, task=POWER, handle=47, record=arm["record"], remaining_q32=arm["duration"],
                  deadline=arm["now"] + arm["duration"])
    ordered(rows, short, request, payload, store, reply, other, paired, arm, armed, switch, wait)
    assert wait is rows[-1] and arm["now"] < fan_deadline < wait["deadline"]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(PRIOR)
    fan, later = pending_wait("power-delay")
    now = fan["deadline"] - remaining(fan, later)
    controls = [(READ, "physical"), (STORE, "value"), (DEVICE, "driver"), (MESSAGE, "tx"),
                (WRITE, "physical"), (PAIR, "queued"), (ARM, "duration"), (ARM, "now"), (ARM, "record")]
    verify(EXPECTED, "POWER_DELAY", lambda rows: check(rows, prior, fan["deadline"], now), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
