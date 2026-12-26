"""Follow the pending local client and three shared EEPROM poll cycles."""

import struct
import sys

from check_dhcp6_client_trace import EXPECTED as CLIENT, IMMEDIATE, PAGE, PENDING
from check_eeprom_cycles import BOUNDARY, FRAME, LOOKUP, POLL, PRIOR, check_cycle
from check_eeprom_frames import TASKS, check_stack, dispatch
from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SUPERVISOR, SWITCH, Rows, load_rows, matching, ordered, single
from check_worker_delays_trace import EXPECTED as WORKERS, OCCUPIED

EXPECTED = CLIENT.with_name("client-timers.ndjson.gz")
SOURCE = "IdleTask source during PJFS dispatch"
BOARD = "exploratory svcsILO board read"
CALLBACK = "DHCPv6 timer callback frame"
RETURN = "DHCPv6 timer returned"
RELEASE = "DHCPv6 link released"
NEXT = "DHCPv6 subsequent send pending"
RTC_RELEASE = "RTC release observed"


def check_client(rows: Rows, prior: Rows) -> None:
    """Bind each timer to its interrupted wait and the separate live send."""
    initial = single(prior, PENDING)
    task = initial["task"]
    sends = [initial, *matching(rows, NEXT, task=task)]
    assert [row["handle"] for row in sends] == [85, 89, 93, 97]
    history = prior + rows
    frames = matching(rows, CALLBACK)
    assert len(frames) == 3
    for send, frame, following in zip(sends[:-1], frames, sends[1:], strict=True):
        handle = send["handle"]
        assert send["receiver"] == initial["receiver"] == frame["receiver"]
        assert frame["request"] == send["request"] and frame["task"] == task
        assert frame["handle"] == handle + 2 and frame["timer_root"] == 0
        assert (frame["timer"], frame["pending"]) == (send["request"] + 64, send["request"] + 128)
        data = bytes.fromhex(frame["frame"])
        assert len(data) == 76 and struct.unpack_from("<4I", data) == (handle + 2, 0x43994, 127, 1)
        assert struct.unpack_from("<II", data, 56) == (frame["sp"] + 76, send["resume"])
        assert frame["sp"] == 0x4B38
        post = single(history, SUPERVISOR, partition=3, handle=handle + 2, operation=59, r3=handle + 1, status=0)
        start = rows.index(frame)
        switch, wait, resume, signal, leave, returned, released, result = rows[start + 1:start + 9]
        assert switch["event"] == SWITCH and switch["next_task"] == resume["task"] == task
        assert switch["partition"] == 6 and switch["sp"] == frame["sp"]
        assert wait["task"] == switch["task"] and wait["event"] == "native peer timer wait"
        assert resume["event"] == RESUME and resume["entry"] == switch["pc"] == 0x17A3F04
        assert signal["event"] == SUPERVISOR and (signal["handle"], signal["operation"], signal["status"]) == (
            handle - 1, 88, 0)
        assert leave["event"] == "provider callback return" and leave["operation"] == 168
        assert returned["event"] == RETURN and returned["receiver"] == send["receiver"]
        assert leave["task"] == returned["task"] == released["task"] == task
        assert leave["pc"] == returned["pc"] == send["resume"] and leave["sp"] == returned["sp"] == 0x4B84
        assert released["event"] == RELEASE and released["request"] == send["request"]
        assert released["handle"] == handle and released["sender_peer"] == 0
        assert released["receiver_peer"] != send["request"]
        assert result["event"] == SUPERVISOR and (result["handle"], result["operation"], result["status"]) == (1, 0, 0)
        first, second = matching(rows, PAGE, task=task, request=following["request"])
        immediate = single(rows, IMMEDIATE, task=task, handle=following["handle"])
        assert first == second and first["receive"] == following["receiver"] == initial["receiver"]
        assert immediate["request"] == following["request"] and immediate["cursor"] == 0x43E78
        assert following["cursor"] == 0x43E58 and first["address"] & 0x1FFFFFF == 0x43E28
        ordered(history, send, post, frame, released, first, immediate, second, following)
    assert len(matching(rows, RETURN)) == len(matching(rows, RELEASE)) == 3
    assert rows.index(single(rows, SUPERVISOR, partition=3, handle=99, operation=59, status=0, r3=98)) > rows.index(sends[-1])


def check_idle(rows: Rows, activation: dict) -> None:
    """Check both PJFS participants and separate later lookups from VFS retries."""
    task = activation["child"]
    assert (activation["priority"], activation["handle"]) == (1, 152)
    source = single(rows, SOURCE, task=task, command=4)
    assert activation["bottom"] <= source["descriptor"] < activation["top"]
    assert source["physical"] == 0x240A1000 and source["request"] == 0x240B98C0
    worker = source["worker"]
    switch = single(rows, SWITCH, task=task, next_task=worker, handle=50, operation=152)
    delivered = single(rows, "svcsILO filesystem header and path delivered", client=task, worker=worker,
                       selected=worker, receive_request=source["receiver"], descriptor=source["descriptor"])
    assert (delivered["header_bytes"], delivered["path_bytes"]) == (72, 0)
    reply = single(rows, "PJFS client reply completed", task=task, worker=worker, status=0, first_bytes=16)
    calls = matching(rows, LOOKUP, task=task, name="__ghs_VFSClientConnection")
    assert len(calls) == 33 and all(row["response_word"] == 138 for row in calls)
    exhausted = single(rows, "svcsILO VFS exhausted", task=task, result=138)
    reads = matching(rows, BOARD, task=task)
    assert [(r["pc"], r["physical"] - 0xC0000000, r["size"], r["value"]) for r in reads] == [
        (0x10498, 0x62, 2, 0), (0x104BC, 0x50, 4, 0), (0x4578C, 0x88, 4, 0), (0x45790, 0x8C, 4, 0)]
    later = matching(rows, LOOKUP, task=task, name="secmgr_service")
    assert later and all(r["response_word"] == 138 for r in later)
    ordered(rows, source, switch, delivered, reply, *calls, exhausted, *reads, *later)


def check_rtc(rows: Rows, queue: dict) -> None:
    """Verify that the two RTC workers trade roles before the next I²C request."""
    first, second = matching(rows, OCCUPIED)
    assert first["slot"] == second["slot"] and first["handle"] == second["handle"] == 64
    assert first["task"] == second["owner"] == second["selected"] == 0x225A5000
    assert first["owner"] == second["task"] == queue["rtc"] and second["node"] == queue["tx"]
    release = single(rows, RTC_RELEASE, task=first["task"], slot=first["slot"])
    assert (release["owner"], release["head"], release["count"]) == (0, 0, 0)
    before, after = matching(rows, SUPERVISOR, partition=4, handle=64, operation=151, status=0)
    start = rows.index(second)
    assert rows[start + 1]["event"] == RESUME and rows[start + 1]["task"] == second["owner"]
    resume = next(r for r in rows[start:] if r["event"] == RESUME and r["task"] == second["task"])
    queued = matching(rows, "RTC returns to I2C queue", task=queue["rtc"], request=queue["tx"])[-1]
    ordered(rows, first, before, second, release, after, resume, queued)


def check_polls(rows: Rows, queue: dict, workers: Rows, client: Rows, launch: dict) -> None:
    """Include the earlier half of attempt five when checking full poll intervals."""
    start = matching(workers, BOUNDARY)[-1]
    history = workers[workers.index(start) + 1:] + client + rows
    boundaries = matching(rows, BOUNDARY)
    assert len(boundaries) == 6 and rows[-1] is boundaries[-1]
    for count, end in zip((5, 4, 3), boundaries[1::2], strict=True):
        split = history.index(end) + 1
        check_cycle(history[:split], queue, start, count)
        start, history = end, history[split:]
    for frame, poll in zip(matching(rows, FRAME), matching(rows, POLL), strict=True):
        assert frame["task"] == poll["task"] == launch["child"]
        assert (frame["pc"], frame["count"]) == (poll["pc"], poll["count"])
        check_stack(frame["frames"], launch["sp"], frame["sp"], False)
    fan = matching(rows, LOOKUP, task=start["fan"], name="pwrmgr_api")
    assert len(fan) == 56 and all(r["response_word"] == 138 for r in fan)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    tasks, queue = load_rows(TASKS), load_rows(PRIOR)[0]
    workers, client = load_rows(WORKERS), load_rows(CLIENT)
    idle = single(tasks, "provider activation request", name="IdleTask")
    launch = dispatch(tasks)

    def check(rows: Rows) -> None:
        check_client(rows, client)
        check_idle(rows, idle)
        check_rtc(rows, queue)
        check_polls(rows, queue, workers, client, launch)

    controls = [(SOURCE, "request"), (SOURCE, "receiver"), (BOARD, "physical"), (BOARD, "value"),
                (CALLBACK, "timer"), (CALLBACK, "pending"), (CALLBACK, "receiver"), (CALLBACK, "sp"),
                (RETURN, "receiver"), (RELEASE, "sender_peer"), (NEXT, "cursor"), (OCCUPIED, "owner"),
                (RTC_RELEASE, "head"), (RTC_RELEASE, "count"), (POLL, "count"), (BOUNDARY, "owner")]
    verify(EXPECTED, "CLIENT_TIMERS", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
