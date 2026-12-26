"""Distinguish a local callback, a pending send and a separate timer."""

import sys

from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SUPERVISOR, SWITCH, Rows, load_rows, matching, ordered, single
from check_worker_delays_trace import EXPECTED as PREVIOUS

EXPECTED = PREVIOUS.with_name("dhcp6-client.ndjson.gz")
PAGE = "native InetServer request page"
COPY = "DHCPv6 buffer copied"
IMMEDIATE = "DHCPv6 immediate transfer"
PENDING = "DHCPv6 send pending"
ENTRY = "provider callback entry"
RETURN = "provider callback return"
IDLE = "idle clock delivery"


def check(rows: Rows, handoff: dict) -> None:
    """Follow the selected client through the synchronous copy and both sends."""
    task = handoff["next_task"]
    assert handoff["event"] == SWITCH and task == 0x2256E000
    assert rows[0]["event"] == RESUME and rows[0]["task"] == task
    assert rows[0]["entry"] == handoff["pc"] == 0x1780A28
    prefix = rows[0]["prefix"]
    copied = single(rows, COPY)
    index = rows.index(copied)
    page, unpaired, reply = rows[index - 1], rows[index + 1], rows[index + 2]
    assert page["event"] == PAGE and page["task"] == task and page["server"] == 0x27FFA000
    assert page["request"] == copied["request"] == 0x225781C0
    assert page["receive"] == copied["receiver"] == 0x2637ED00
    assert copied["address"] == prefix + 0x437B8 and copied["physical"] == 0x225537B8
    assert copied["destination"] == 0x205879D8
    assert copied["stores"] == [[0x200B301C, offset, 4] for offset in range(0, 24, 4)] + [[0x200B3038, 24, 4]]
    assert unpaired["event"] == "native InetServer transfer unpaired" and unpaired["task"] == task
    assert unpaired["handle"] == 80 and unpaired["cursor"] == 0x4D88 and unpaired["sender_r0"] == 0
    assert reply["event"] == SUPERVISOR and (reply["handle"], reply["operation"], reply["status"]) == (80, 152, 0)

    def service(handle: int, operation: int, argument: int) -> dict:
        return single(rows, SUPERVISOR, partition=3, handle=handle, operation=operation, status=0, r3=argument)

    first, second = matching(rows, PAGE, task=task, request=0x225787C0)
    assert first == second and first["receive"] == copied["receiver"] and first["server"] == page["server"]
    assert first["address"] == prefix + 0x43D8C and first["physical"] == copied["physical"] & ~4095
    done = single(rows, IMMEDIATE, task=task, handle=85)
    pending = single(rows, PENDING, task=task, handle=85)
    assert done["request"] == pending["request"] == first["request"]
    assert done["cursor"] == 0x43DDC and pending["cursor"] == 0x43DBC
    assert pending["receiver"] == second["receive"]
    enter = single(rows, ENTRY, task=task)
    leave = single(rows, RETURN, task=task)
    assert (enter["handle"], enter["operation"], enter["pc"]) == (85, 60, 0x17A3F04)
    assert enter["saved_sp"] == leave["sp"] and enter["resume"] == leave["pc"] == pending["resume"]
    assert leave["operation"] == 168
    idle = single(rows, IDLE, task=task)
    assert (idle["handle"], idle["operation"]) == (84, 153) and idle["now"] == idle["deadline"] + 1
    assert rows[-1] is idle
    ordered(rows, copied, reply, service(60, 63, 85), first, done, enter, service(84, 88, 80), leave,
            service(84, 153, 0), second, pending, service(85, 60, 80), service(6, 67, 86),
            service(86, 70, 19264), service(60, 63, 87), service(87, 59, 86), idle)


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    prior = load_rows(PREVIOUS)[-1]
    controls = [(COPY, field) for field in ("address", "physical", "destination", "request", "receiver")]
    controls += [(IMMEDIATE, "cursor"), (ENTRY, "handle"), (RETURN, "sp"), (PENDING, "receiver"),
                 (PENDING, "cursor"), (PENDING, "resume"), (IDLE, "deadline")]
    verify(EXPECTED, "DHCP6_CLIENT", lambda rows: check(rows, prior), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
