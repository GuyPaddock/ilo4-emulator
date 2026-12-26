"""Tie scheduled HEALTH delays to the workers registered during cold startup."""

import struct
import sys

from check_eeprom_cycles import BLOCK, DELAY, EXPECTED as PREVIOUS, FRAME, PRIOR, check_cycle
from check_eeprom_frames import TASKS, check_stack, dispatch
from check_eeprom_queue_trace import BOUNDARY, LOOKUP, MAP, POLL, REPLY, SEND
from check_fan_startup_trace import EXPECTED as FAN
from check_peci_clients_trace import verify
from check_thermal_workers_trace import (
    CPU_READY, DOMAINS, EXPECTED as THERMAL, READY, RESUME, SUPERVISOR, SWITCH, WAIT,
    Rows, load_rows, matching, ordered, single,
)

EXPECTED = PREVIOUS.with_name("worker-delays.ndjson.gz")
SLEEP = "HEALTH worker sleep"
OCCUPIED = "RTC semaphore occupied"
STOPPED = "HEALTH child in state four"
SELECTOR = "HEALTH DIMM selector read"


def check_waits(rows: Rows, child: dict, timer: int, sites: list[tuple[int, int]]) -> None:
    """Bind each caller and converted stack argument to the kernel wait it caused.

    Args:
        rows: Scheduled events after the sixth poll was queued.
        child: Registration from the worker's original startup trace.
        timer: Private timer handle from that first dispatch.
        sites: Expected sequence of return addresses and microsecond arguments.
    """
    task = child["child"]
    calls = matching(rows, SLEEP, task=task)
    assert [(r["link"], r["delay_us"]) for r in calls] == sites
    assert len({call["argument"] for call in calls}) == 1
    arms = matching(rows, SUPERVISOR, partition=8, handle=timer, operation=70)
    switches = matching(rows, SWITCH, task=task, handle=timer, operation=153)
    waits = matching(rows, WAIT, task=task, handle=timer)
    sequence = []
    for call, arm, switch, wait in zip(calls, arms, switches, waits, strict=True):
        assert call["name"] == child["name"] and call["pc"] == 0x17A5380
        assert child["stack"][0] <= call["argument"] <= child["stack"][1] - 8
        ticks = (call["delay_us"] << 32) // 1_000_000
        assert (call["seconds"], call["fraction"]) == divmod(ticks, 1 << 32)
        assert arm["status"] == 0 and switch["state"] == 21 and wait["remaining_q32"] == ticks
        sequence.extend((call, arm, switch, wait))
    ordered(rows, *sequence)


def check_workers(rows: Rows, cpu: dict, thermal: Rows, bmic: dict, queue: dict) -> None:
    """Check the intervening task changes against native dispatch and task records.

    Args:
        rows: Events through the count-five requeue.
        cpu: Original CPU worker registration.
        thermal: Thermal startup trace including DIMM and millbrook registrations.
        bmic: Original child record for handle 308.
        queue: I²C queue identities from the RTC and messaging exchange.
    """
    dimm = single(thermal, READY, name="DIMM temperature mon")
    mill = single(thermal, READY, name="millbrook")
    check_waits(rows, cpu, 237, [(0x4056C, 1_000_000)] * 5)
    check_waits(rows, dimm, 238, [(0x44AF4, 1000), (0x44AEC, 10_000_000)])
    first, second = matching(rows, SLEEP, task=dimm["child"])
    short, long = matching(rows, WAIT, task=dimm["child"])
    selector = single(rows, SELECTOR, task=dimm["child"], pc=0x834B4, physical=0x80200070, value=0)
    mill_read = single(rows, "HEALTH millbrook selector read", task=mill["child"],
                       pc=0x834B4, physical=0x80200070, value=0)
    blocked = single(rows, OCCUPIED, operation=150, handle=64, owner=queue["rtc"], task=0x225A5000)
    switch = single(rows, SWITCH, task=blocked["task"], operation=150, handle=64, state=21,
                    next_task=blocked["selected"])
    resumed = rows[rows.index(blocked) + 1]
    assert resumed["event"] == RESUME and resumed["task"] == blocked["selected"]
    child = single(rows, STOPPED, task=bmic["child"], handle=bmic["handle"], operation=55, state=4)
    idle = single(rows, "idle clock delivery", task=bmic["child"], handle=308, operation=55)
    wake = matching(rows, RESUME, task=dimm["child"])[-1]
    ordered(rows, switch, blocked, resumed, mill_read, first, short, child, idle, wake, selector, second, long)


def check_callback(rows: Rows) -> None:
    """Follow the native RTC timer from the wait through the callback's reply.

    Args:
        rows: Combined worker and RTC observations across the timer deadline.
    """
    blocked = single(rows, OCCUPIED)
    task = blocked["task"]
    frame = single(rows, "RTC timer callback frame", task=task, timer_root=0, device_root=blocked["node"])
    data = bytes.fromhex(frame["frame"])
    assert len(data) == 76 and struct.unpack_from("<4I", data) == (95, 0x2FD4, 2, 1)
    assert struct.unpack_from("<2I", data, 56) == (frame["sp"] + 80, 0x1780A28)
    assert frame["sp"] == 0x2B30
    switched = single(rows, SWITCH, next_task=task, pc=0x17A3F04, sp=frame["sp"], partition=6)
    resumed = single(rows, RESUME, task=task, entry=switched["pc"])
    start = rows.index(resumed)
    replies = rows[start + 1:start + 8]
    assert all(r["event"] == SUPERVISOR and r["partition"] == 4 and r["status"] == 0 for r in replies)
    assert [(r["handle"], r["operation"]) for r in replies] == [
        (62, 64), (95, 61), (1, 169), (95, 64), (96, 70), (96, 188), (82, 106)]
    copied = rows[start + 8]
    assert copied["event"] == "native single-page service copy" and copied["task"] == task
    assert copied["worker"] == 0x24BFC000 and copied["length"] == 60 and copied["reply"] == 1
    ordered(rows, blocked, frame, switched, resumed, copied)


def check_transfers(rows: Rows, endpoint: int) -> None:
    """Pair each later client's send with the same two records on reply.

    Args:
        rows: Scheduled observations through the next poll.
        endpoint: Shared endpoint from the earlier network transfers.
    """
    for task, handle in ((0x2411B000, 137), (0x2477F000, 109), (0x2256E000, 79)):
        views = matching(rows, MAP, task=task)
        assert views
        chain = []
        for view, send, reply in zip(views, matching(rows, SEND, sender=task),
                                     matching(rows, REPLY, receiver=task), strict=True):
            assert view["handle"] == handle and view["endpoint"] == endpoint
            assert send["source"] == view["address"] & 0x1FFFFFF
            assert send["receiver"] == reply["sender"] == 0x2250F000
            assert (send["tx"], send["rx"]) == (reply["rx"], reply["tx"])
            assert send["length"] == reply["length"] == 860
            assert send["first"] == 316 and reply["destination"] == send["source"] + 32
            chain.extend((view, send, reply))
        ordered(rows, *chain)


def check(rows: Rows, queue: dict, previous: dict, launch: dict, cpu: dict, thermal: Rows, bmic: dict,
          endpoint: int) -> None:
    """Compare the poll, registered workers and service users with their earlier identities.

    Args:
        rows: Cold continuation up to the network client's dispatch.
        queue: Shared RTC and EEPROM queue records.
        previous: Last recorded boundary at poll count six.
        launch: Messaging constructor record and initial stack.
        cpu: Original CPU activation.
        thermal: Original DIMM and millbrook registrations.
        bmic: Child created with handle 308.
        endpoint: Previously observed NetworkService client endpoint.
    """
    _, boundary = matching(rows, BOUNDARY)
    stop = rows.index(boundary) + 1
    check_cycle(rows[:stop], queue, previous, 6)
    for frame, poll in zip(matching(rows, FRAME), matching(rows, POLL), strict=True):
        assert frame["task"] == poll["task"] == launch["child"]
        assert (frame["pc"], frame["count"]) == (poll["pc"], poll["count"])
        check_stack(frame["frames"], launch["sp"], frame["sp"], False)
    fan = previous["fan"]
    for section, count in ((rows[:stop], 24), (rows[stop:], 17)):
        for task, name in ((fan, "pwrmgr_api"), (cpu["parent"], "pwrmgr_api"),
                           (597229568, "hostService"), (593616896, "iLOService")):
            replies = matching(section, LOOKUP, task=task, name=name)
            assert [row["response_word"] for row in replies] == [138] * count
    waits = [r for r in rows if r["event"] in (WAIT, BLOCK) and r["task"] == fan]
    assert len(waits) == 41 and all(r["handle"] == 407 and r["remaining_q32"] == DELAY for r in waits)
    assert not matching(rows, "HEALTH fan output or release site")
    check_workers(rows, cpu, thermal, bmic, queue)
    check_callback(rows)
    check_transfers(rows, endpoint)
    suspended = single(rows, "partition 3 task suspended", task=0x2256B000, handle=68, operation=98, state=5)
    client = single(rows, LOOKUP, name="NetworkService", task=0x2256E000, handle=79, target=endpoint,
                    response_word=0)
    sends = matching(rows, SEND, sender=client["task"])
    assert len(sends) == 4 and len(matching(rows, SEND, sender=0x2477F000)) == 6
    final = single(rows, REPLY, receiver=client["task"], destination=17624)
    assert rows[-1]["event"] == SWITCH and rows[-1]["next_task"] == client["task"]
    ordered(rows, boundary, suspended, client, sends[0], sends[-1], final, rows[-1])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    history = load_rows(PRIOR)
    previous = load_rows(PREVIOUS)[-1]
    inputs = (history[0], previous, dispatch(load_rows(TASKS)), single(load_rows(DOMAINS), CPU_READY),
              load_rows(THERMAL), single(load_rows(FAN), "HEALTH next child prepared", name="encrypt_bmic"),
              matching(history, MAP)[0]["endpoint"])
    controls = [(SLEEP, "link"), (SLEEP, "fraction"), (SLEEP, "argument"), (OCCUPIED, "node"),
                (OCCUPIED, "owner"), (STOPPED, "state"), (SELECTOR, "physical"), (FRAME, "sp"),
                ("RTC timer callback frame", "sp"), ("partition 3 task suspended", "handle"),
                (BOUNDARY, "owner"), (POLL, "count"), (MAP, "endpoint"), (SEND, "rx"), (REPLY, "destination")]
    verify(EXPECTED, "WORKER_DELAYS", lambda rows: check(rows, *inputs), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
