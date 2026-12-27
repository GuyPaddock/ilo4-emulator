"""Check the ERS callback and the idle handoff during the penultimate EEPROM poll."""

import struct
import sys

from check_client_timers import CALLBACK, EXPECTED as PREVIOUS, NEXT, OCCUPIED, RELEASE, RETURN
from check_eeprom_cycles import FRAME, LOOKUP, POLL, PRIOR, check_cycle
from check_eeprom_frames import TASKS, check_stack, dispatch
from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SUPERVISOR, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = PREVIOUS.with_name("ers-wait.ndjson.gz")
USB = PREVIOUS.with_name("health-provider-usb.ndjson.gz")
ERS = "ERS timer callback frame"
IDLE = "idle clock delivery"


def check_ers(rows: Rows, queued: dict) -> None:
    """Match the posted record to the callback and distinguish frame base from SP."""
    task = queued["task"]
    frame = single(rows, ERS, task=task, endpoint=queued["slot"])
    assert frame["pending"] == 0x24F5A0C0 and frame["timer"] == 0x24C13E40
    data = bytes.fromhex(frame["frame"])
    assert len(data) == 76 and struct.unpack_from("<4I", data) == (57, 0x17D8710, 2, 1)
    saved_sp, pc = struct.unpack_from("<II", data, 56)
    assert frame["local"] == 0x1FEC34 == saved_sp - len(data)
    assert frame["sp"] == (frame["local"] & ~7) == 0x1FEC30
    start = rows.index(frame)
    switch, wait, resume, first, second, returned, arm, cleanup = rows[start + 1:start + 9]
    assert switch["event"] == SWITCH and switch["partition"] == 6 and switch["next_task"] == task
    assert switch["sp"] == frame["sp"] and wait["task"] == switch["task"]
    assert resume["event"] == RESUME and resume["partition"] == 35 and resume["task"] == task
    assert resume["entry"] == switch["pc"] == 0x17A3F04
    assert [(r["handle"], r["operation"]) for r in (first, second, arm, cleanup)] == [
        (2, 61), (2, 190), (47, 70), (57, 64)]
    assert all(r["event"] == SUPERVISOR and r["partition"] == 35 and r["status"] == 0
               for r in (first, second, arm, cleanup))
    assert returned["event"] == "provider callback return" and returned["task"] == task
    assert returned["operation"] == 168 and returned["pc"] == pc == 0x1780A28
    assert returned["sp"] == saved_sp
    timer = matching(rows, "timer blocked into idle", task=task)[0]
    assert timer["handle"] == 47 and timer["record"] == frame["timer"] and timer["remaining_q32"] == 1 << 29
    ordered(rows, frame, returned, arm, cleanup, timer)


def check_clients(rows: Rows, previous: Rows, queue: dict) -> None:
    """Keep the network timer, RTC semaphore and fan wait in their own namespaces."""
    prior = single(previous, NEXT, handle=97)
    frame = single(rows, CALLBACK, task=prior["task"], request=prior["request"], handle=99, timer_root=0)
    assert struct.unpack_from("<4I", bytes.fromhex(frame["frame"])) == (99, 0x43994, 127, 1)
    returned = single(rows, RETURN, task=prior["task"], receiver=prior["receiver"], pc=prior["resume"])
    assert returned["sp"] == frame["sp"] + 76
    release = single(rows, RELEASE, task=prior["task"], handle=97, request=prior["request"], sender_peer=0)
    assert release["receiver_peer"] != prior["request"]
    pending = single(rows, NEXT, task=prior["task"], handle=101, receiver=prior["receiver"], cursor=0x43E58)
    assert pending["request"] != prior["request"]
    earlier = matching(previous, OCCUPIED)[0]
    blocked = single(rows, OCCUPIED, slot=earlier["slot"], task=earlier["task"], owner=queue["rtc"])
    assert blocked["node"] == earlier["node"] and (blocked["handle"], blocked["operation"]) == (64, 150)
    index = rows.index(blocked)
    setup = rows[index - 3:index]
    assert [(r["handle"], r["operation"]) for r in setup] == [(95, 64), (96, 70), (95, 59)]
    assert all(r["event"] == SUPERVISOR and r["partition"] == 4 and r["status"] == 0 for r in setup)
    assert setup[-1]["r3"] == 96
    delivery = rows[index + 1]
    assert delivery["event"] == IDLE and delivery["idle"] == blocked["selected"] != blocked["owner"]
    assert delivery["task"] == blocked["task"] and delivery["operation"] == 150
    assert delivery["now"] == delivery["deadline"] + 1
    assert rows[index + 2]["event"] == RESUME and rows[index + 2]["partition"] == 6
    ordered(rows, frame, returned, release, pending, blocked, delivery)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    queue = load_rows(PRIOR)[0]
    launch = dispatch(load_rows(TASKS))
    usb = load_rows(USB)
    queued = single(usb, "task queued on endpoint", task=0x24F5B000, handle=62)
    post = matching(usb, SUPERVISOR, partition=35, handle=57, operation=59, r3=47, status=0)[-1]
    ordered(usb, post, queued)

    def check(rows: Rows) -> None:
        check_ers(rows, queued)
        check_clients(rows, previous, queue)
        check_cycle(rows, queue, previous[-1], 2)
        assert len(matching(rows, LOOKUP, task=previous[-1]["fan"], name="pwrmgr_api")) == 24
        for frame, poll in zip(matching(rows, FRAME), matching(rows, POLL), strict=True):
            assert frame["task"] == poll["task"] == launch["child"]
            assert (frame["pc"], frame["count"]) == (poll["pc"], poll["count"])
            check_stack(frame["frames"], launch["sp"], frame["sp"], False)

    controls = [(ERS, key) for key in ("local", "sp", "pending", "timer", "endpoint")]
    controls += [(CALLBACK, "request"), (RELEASE, "handle"), (NEXT, "cursor"), (OCCUPIED, "selected"),
                 (OCCUPIED, "owner"), (POLL, "count")]
    verify(EXPECTED, "ERS_WAIT", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
