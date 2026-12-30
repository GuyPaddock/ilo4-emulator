"""Check a recorded timeout against the two pending queues and the interrupted caller."""

from collections import Counter
import struct
import sys

from check_peci_clients_trace import EXPECTED as CLIENTS, QUEUED, verify
from check_peci_start_trace import SCAN, RESUME, SUPERVISOR, SWITCH, load_rows, matching
from check_peci_wait_trace import EXPECTED as WAIT_TRACE, WAIT

EXPECTED = WAIT_TRACE.with_name("peci-timeout.ndjson.gz")
SAMPLE = "modeled idle sample"
TICK = "idle clock delivery"
FRAME = "HEALTH timer callback frame"
QUEUE = "HEALTH PECI callback queue"
RESTORE = "HEALTH callback return"
RESULT = "HEALTH PECI return"
FINAL = "HEALTH PECI timeout cleanup"
COPY = "queued BLACKBOX delivery"
REPLY = "BLACKBOX reply progress"
RTC = "RTC queued transfer"
JSON = "JSON notification transfer"


def check_blackbox(rows: list[dict], pmci: dict, feeder: dict, pmci_prefix: int, feeder_prefix: int) -> None:
    """Check both logger clients using the address prefixes for this schedule.

    Args:
        rows: Trace through the first timeout.
        pmci: Send queued before the monitor was created.
        feeder: Queue snapshot from PECI feeder startup.
        pmci_prefix: PMCI address prefix expressed in 32 MiB units.
        feeder_prefix: HEALTH address prefix expressed in 32 MiB units.
    """
    assert feeder["root"] == pmci["request"] and feeder["server"] == pmci["remote"]
    copies = matching(rows, COPY)
    replies = matching(rows, REPLY)
    assert len(replies) == 267 and len(copies) == 56
    assert Counter(r["count"] for r in replies) == {4: 264, 8: 3}
    assert all(r["capacity"] == 2120 for r in replies)
    assert [(r["tx"], r["rx"]) for r in copies[:2]] == [
        (pmci["request"], copies[0]["rx"]), (feeder["request"], copies[0]["rx"])]
    for sender, prefix, queued, total in ((feeder, feeder_prefix, 49, 49), (pmci, pmci_prefix, 7, 211)):
        delivered = matching(rows, COPY, tx=sender["request"])
        assert len(delivered) == queued
        assert all(r["source"] >> 25 == prefix and r["length"] == 4164 for r in delivered)
        assert len(matching(rows, REPLY, rx=sender["request"])) == total
    pending = None
    for row in rows:
        if row["event"] == COPY:
            assert pending is None
            pending = row["rx"], row["tx"]
        elif row["event"] == REPLY and pending:
            assert pending == (row["tx"], row["rx"])
            pending = None
    assert pending is None
    direct = matching(rows, "PMCI BLACKBOX delivery")
    assert len(direct) == 204 and all(r["task"] == pmci["task"] and r["length"] == 4164 for r in direct)


def check_peers(rows: list[dict], pmci: dict, feeder: dict) -> None:
    """Verify the original empty-table schedule and the completed RTC transfer.

    Args:
        rows: Trace through cleanup.
        pmci: Original pending PMCI request.
        feeder: Original PECI feeder request.
    """
    check_blackbox(rows, pmci, feeder, 4, 6)
    assert [r["size"] for r in matching(rows, JSON)] == [22]
    rtc, = matching(rows, RTC)
    assert rtc["size"] == 1116
    assert [(r["task"], r["payload"]) for r in matching(rows, "RTC GPIO request")] == [
        (rtc["receiver"], "e10107070000000000000000"), (rtc["receiver"], "e102027e0100000000000000")]


def check_dispatches(rows):
    """Follow explicit selections without inferring a wake target from the idle caller."""
    starts = [index for index, row in enumerate(rows) if row["event"] == RESUME]
    assert len(starts) == 1215 and len(matching(rows, SWITCH)) == 660
    for start, stop in zip(starts, starts[1:]):
        current, following = rows[start], rows[stop]
        boundaries = [r for r in rows[start:stop] if r["event"] in (SWITCH, TICK)]
        if not boundaries:
            reply = rows[stop - 1]
            assert reply["event"] == "service queue registration reply" and reply["name"] == "CHIF_SVC_MSGQ_2"
            assert current["task"] == reply["task"] == following["task"]
            continue
        assert len(boundaries) == 1
        boundary = boundaries[0]
        assert boundary["task"] == current["task"]
        if boundary["event"] == SWITCH:
            assert (boundary["next_task"], boundary["pc"]) == (following["task"], following["entry"])


def check(rows, wait, pmci, feeder):
    task, deadline = wait["task"], wait["deadline"]
    assert len(rows) == 9907 and rows[0]["task"] == wait["selected"]
    check_dispatches(rows)
    ticks = matching(rows, TICK)
    assert len(ticks) == 554 and deadline - wait["now"] == 1 << 31
    assert all(a["now"] < b["now"] and a["counter"] < b["counter"] for a, b in zip(ticks, ticks[1:]))
    assert ticks[-1]["now"] == deadline and ticks[-1]["counter"] - ticks[0]["counter"] == 499999
    samples = matching(rows, SAMPLE)
    assert [r["delay"] for r in samples] == [1000] * 499 + [946]
    counters = {r["counter"] for r in ticks}
    for r in samples:
        assert r["counter"] == r["base"] + r["delay"] and r["counter"] in counters
        assert r["health_deadline"] == deadline and r["task"] == ticks[-1]["task"]
    check_peers(rows, pmci, feeder)
    check_callback(rows, wait, ticks[-1], samples[-1]["task"])


def check_callback(rows: list[dict], wait: dict, expiry: dict, selected: int, *, alias: int = 191) -> None:
    """Check wake, queue cancellation, context restoration and native timeout handling.

    Args:
        rows: Schedule through cleanup, excluding any later table samples.
        wait: Parent device and timer nodes at the start of the wait.
        expiry: Final delivered clock before the timer callback.
        selected: Expected task after HEALTH restores its priority.
        alias: Expected reference number released on this transaction.
    """
    task = wait["task"]
    frame, = matching(rows, FRAME)
    resume, = matching(rows, RESUME, task=task)
    assert rows[-20:-17] == [expiry, frame, resume]
    assert frame["task"] == task and frame["timer_root"] == 0 and frame["device_root"] == wait["node"]
    assert resume["entry"] == 0x17A3F04 and resume["partition"] == 8
    words = struct.unpack("<19I", bytes.fromhex(frame["frame"]))
    assert words[:4] == (190, 0x17D8710, 2, 1)
    assert [(r["operation"], r["device_root"]) for r in matching(rows, QUEUE)] == [(61, wait["node"]), (190, 0)]
    first, second, restore = rows[-17], rows[-15], rows[-13]
    assert [first, second] == matching(rows, QUEUE) and restore["event"] == RESTORE
    assert first["task"] == second["task"] == restore["task"] == task
    assert restore["operation"] == 168 and words[14:16] == (restore["sp"], restore["pc"])
    assert restore["sp"] == frame["sp"] + 76 and restore["pc"] == 0x1780A28
    assert [(r["handle"], r["operation"], r["status"]) for r in matching(rows[-18:], SUPERVISOR)] == [
        (2, 61, 0), (2, 190, 0), (66, 70, 0), (190, 64, 0), (1, 0, 0), (145, 88, 0), (4, 32, 0)]
    assert [(r["pc"], r["status"]) for r in matching(rows, RESULT, task=task)] == [
        (0x5AC7C, 209), (0x5AD50, 209), (0x5ADA4, 4)]
    switch, final = rows[-2:]
    assert switch["event"] == SWITCH and switch["task"] == task and switch["next_task"] == selected
    assert (switch["state"], switch["priority"], switch["handle"], switch["operation"]) == (0, 127, 4, 33)
    assert alias in (191, 193)
    assert final == dict(event=FINAL, task=task, node=wait["node"], reference=alias << 6, now=expiry["now"])


if __name__ == "__main__":
    wait, = matching(load_rows(WAIT_TRACE), WAIT)
    feeder, = matching(load_rows(CLIENTS), QUEUED)
    pmci, = matching(load_rows(SCAN), "pending peer send", handle=168)
    controls = [(SWITCH, "next_task"), (SWITCH, "pc"), (TICK, "task"), (SAMPLE, "delay"), (SAMPLE, "health_deadline"), (TICK, "counter"), (FRAME, "timer_root"),
                (FRAME, "device_root"), (FRAME, "sp"), (QUEUE, "operation"), (QUEUE, "device_root"),
                (RESTORE, "pc"), (RESTORE, "sp"), (RESULT, "status"), (FINAL, "reference"), (FINAL, "now"),
                (COPY, "length"), (COPY, "rx"), (REPLY, "capacity"), (RTC, "size"), (JSON, "size")]
    verify(EXPECTED, "PECI_TIMEOUT", lambda rows: check(rows, wait, pmci, feeder), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
