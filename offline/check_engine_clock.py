"""Compare uninterrupted service entry with two engine clock schedules."""

import sys
from functools import partial

from check_busy_worker import CLOCK, COPY, POLL, WAIT
from check_engine_service import ENGINE, EXPECTED as PRIOR, LOOKUP, RESUME, SWITCH, TRANSFER, filesystem
from check_fan_deadline import engine_time
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, single

RESTART = "supervisor restart"
SEM = "engine semaphore completed before resumption"
RESULT = "initial task supervisor reply"
BUSY = "modeled peripheral busy"
EVENT = "provider event without object"
MODES = {"frozen": 0, "half": 500, "grid": 1000}


def dispatches(rows: Rows) -> None:
    """Match saved task PCs to actual resumes, including same-worker PJFS returns."""
    pending = None
    for index, row in enumerate(rows):
        if row["event"] == SWITCH:
            assert pending is None
            pending = row
        elif row["event"] == RESUME:
            if pending is None:
                assert index == 0 or rows[index-1]["event"] == "PJFS client reply completed"
            else:
                assert (row["task"], row["entry"]) == (pending["next_task"], pending["pc"])
                pending = None
            sample_due = row["task"] == ENGINE and row["entry"] == 0x1780A28
            assert (rows[index+1]["event"] == CLOCK) == sample_due
    assert pending == rows[-2] and pending["next_task"] == ENGINE and pending["pc"] == 0x1780A28


def interruptions(rows: Rows) -> None:
    """Pair each interrupted call with the frame and completion observed on resumption."""
    assert len(matching(rows, RESTART)) == 6
    assert len(matching(rows, SEM)) == 7
    for index, row in enumerate(rows):
        if row["event"] not in (RESTART, SEM):
            continue
        switch = rows[index + 1]
        assert switch["event"] == SWITCH and switch["state"] == 0 and switch["next_task"] == POLL
        assert switch["task"] == row["task"] == ENGINE and switch["operation"] == row["operation"]
        next_entry = next(i for i in range(index + 2, len(rows))
                          if rows[i]["event"] == RESUME and rows[i]["task"] == ENGINE)
        assert rows[next_entry]["entry"] == switch["resume"]
        if row["event"] == RESTART:
            assert (switch["handle"], row["operation"], row["pc"]) == (160, 91, 0x1780A6C)
            result = rows[next_entry + 1]
            assert result["event"] == RESULT and result["status"] == 0 and result["handle"] == 160
            assert result["operation"] == 91 and result["resume"] == row["pc"] + 4 == switch["resume"] + 4
            assert result["r3"] == row["next_r3"] == row["prior_r3"] + 6
        else:
            assert row["record"] == 0x2249C780 and switch["handle"] == row["handle"] == 212
            assert row["operation"] in (88, 153)
            prior, after = (row["prior_depth"], row["prior_owner"]), (row["depth"], row["owner"])
            released, held = (0, 0), (1, ENGINE)
            assert (prior, after) == ((held, released) if row["operation"] == 88 else (released, held))
    assert [r["operation"] for r in matching(rows, SEM)] == [88, 153] * 3 + [88]


def exchanges(rows: Rows) -> None:
    """Check paired message records across the engine's three destinations."""
    posts = matching(rows, EVENT)
    sends = matching(rows, "provider client send")
    replies = matching(rows, "provider client reply")
    assert len(posts) == len(sends) == len(replies) == 8
    route = single(rows, "client shares provider reference", task=ENGINE, handle=58, name="iLOEvents")
    for post, send, reply in zip(posts, sends, replies):
        assert post["task"] == send["task"] == reply["client"] == ENGINE
        assert post["worker"] == send["worker"] == reply["task"] == route["worker"]
        assert post["tx"] == send["request"] == reply["request"] == 0x2249DAC0
        assert post["rx"] == send["peer"] == reply["receive"] == route["receive"]
        assert post["length"] == 40 and send["depth"] == 0
    starts = [i for i, r in enumerate(rows) if r["event"] == "dvi filesystem request" and r["command"] == 8]
    assert len(starts) == 3
    for start, end in zip(starts, starts[1:] + [len(rows)]):
        filesystem(rows[start:end], ENGINE, 68)
    usb = single(rows, LOOKUP, name="usb_service", task=ENGINE, response_word=0, handle=214)
    single(rows, "modeled peripheral resample", task=ENGINE, pc=0x2AE04, physical=0x80200070, width=4, sample=0)
    prior = load_rows(PRIOR)[-3]
    for event, endpoint, worker, count, lengths in (
        (COPY, prior, 0x23844000, 4, (16456, 1880)), (TRANSFER, usb, 0x23485000, 2, (460, 3084))
    ):
        calls = matching(rows, event)
        assert len(calls) == count * 2
        for call, reply in zip(calls[::2], calls[1::2]):
            assert call["sender"] == reply["receiver"] == ENGINE
            assert call["receiver"] == reply["sender"] == worker
            assert call["tx"] == reply["rx"] == 0x2249DAC0 and call["rx"] == reply["tx"]
            for row, length in zip((call, reply), lengths):
                assert row["length"] == length == 4 * row["stores"] == sum(row["split"])
                assert row["reference"] == endpoint["reference"] and row["endpoint"] == endpoint["target"]


def check(mode: str, rows: Rows) -> None:
    """Compare the same initial call, then follow only the requested clock branch."""
    prior = load_rows(PRIOR)
    assert rows[0]["entry"] == prior[-1]["resume"] and rows[0]["task"] == prior[-1]["task"]
    forbidden = {"path", "words", "digest", "sha256", "payload", "message", "first", "second",
                 "third", "fourth", "payload_hex", "reply_hex"}
    assert not any(forbidden.intersection(row) for row in rows)
    if mode == "frozen":
        assert len(rows) == 7 and not matching(rows, CLOCK)
        assert rows[1]["operation"] == 91 and rows[1]["status"] == 0 and rows[1]["r3"] == 859214
        assert rows[5]["event"] == COPY and rows[5]["reference"] == prior[-3]["reference"]
        assert rows[-1]["task"] == ENGINE and rows[-1]["next_task"] == 0x23844000
        return
    frozen = load_rows(PRIOR.with_name("engine-frozen.ndjson.gz"))
    assert rows[0] == frozen[0] and rows[10:15] == frozen[1:6]
    assert rows[15] == dict(frozen[-1], pages=16) and frozen[-1]["pages"] == 20
    timer = load_rows(PRIOR.with_name("busy-grid.ndjson.gz"))[-1]
    start = matching(load_rows(PRIOR.with_name("usb-repoll.ndjson.gz")), CLOCK)[-1]["now"]
    now = engine_time(rows, timer, start, MODES[mode])
    assert now == {"grid": 556292161406, "half": 556234179348}[mode]
    assert [r["index"] for r in matching(rows, BUSY, task=POLL)] == list(range(87233, 87260))
    peer = single(rows, WAIT, task=0x24635000, handle=95)
    assert len(matching(rows[:rows.index(peer)], CLOCK)) * MODES[mode] == 10000
    assert len(matching(rows, WAIT, task=0x2518D000, handle=47)) == int(mode == "grid")
    assert rows[-2]["next_task"] == ENGINE and rows[-1]["task"] == POLL
    dispatches(rows)
    interruptions(rows)
    exchanges(rows)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 3)
    for mode in (sys.argv[1:2] or MODES):
        controls = [(RESUME, "entry"), (COPY, "reference")]
        if mode != "frozen":
            controls += [(SWITCH, "pc"), (CLOCK, "counter"), (CLOCK, "target"), (BUSY, "index"), (WAIT, "remaining_q32"),
                         (RESTART, "next_r3"), (SEM, "prior_depth"), (SEM, "owner"), (EVENT, "rx"),
                         (TRANSFER, "stores"), (TRANSFER, "endpoint")]
        verify(PRIOR.with_name(f"engine-{mode}.ndjson.gz"), "ENGINE_CLOCK", partial(check, mode),
               controls, sys.argv[2] if len(sys.argv) == 3 else None)
