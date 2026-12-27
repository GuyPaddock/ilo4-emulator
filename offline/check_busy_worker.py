"""Check frozen, first-tick and coalesced scheduling from the same peer return."""

import sys
from functools import partial

from check_fan_deadline import busy_retry
from check_listener_peer import EXPECTED, PEER, RESUME, SWITCH
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, single

CLOCK = "modeled runnable clock sample"
CALL = "peer reached supervisor call"
WAIT = "native peer timer wait"
RESULT = "HEALTH service lookup result"
COPY = "partition 19 service copy"
LOG = "USB BLACKBOX delivery"
RETURN = "resumed client BLACKBOX reply"
USB, POLL = 0x234B9000, 0x2264B000
MODES = ("frozen", "tick", "grid")


def usb(rows: Rows) -> None:
    copies = matching(rows, COPY)
    assert len(copies) == 4
    for call, reply in zip(copies[::2], copies[1::2]):
        assert call["sender"] == reply["receiver"] == USB
        assert call["receiver"] == reply["sender"] == 0x23844000
        assert call["tx"] == reply["rx"] == 0x23241300
        assert call["rx"] == reply["tx"] == 0x23854100
        assert call["reference"] == reply["reference"] == 0x234842C0
        for row, length in ((call, 16456), (reply, 1880)):
            assert row["length"] == length == row["stores"] * 4 == sum(row["split"])
    acquired = single(rows, "runtime resource lookup reply", task=USB, name="BLACKBOX", response_word=0)
    assert (acquired["previous_total"], acquired["new_total"], acquired["handle"]) == (414, 415, 415)
    assert acquired["reference"] == acquired["leaf"] + (414 - 53) % 64 * 64
    child = single(rows, "cold startup peer scheduled", handle=394)
    single(rows, "native semaphore wait on unowned object", task=child["task"], handle=390, selected=USB)
    deliveries = matching(rows, LOG)
    replies = matching(rows, RETURN)
    progress = matching(rows, "BLACKBOX reply progress")
    assert len(deliveries) == 22 and len(replies) == len(progress) == 21
    for i, call in enumerate(deliveries):
        assert call["task"] == USB and call["handle"] == 415 and call["length"] == 4164
        if i == len(replies):
            break
        answer, copied = replies[i], progress[i]
        assert call["receive"] == answer["receive"] == copied["tx"]
        assert call["request"] == answer["request"] == copied["rx"]
        assert call["worker"] == answer["worker"] == copied["task"] == 0x24C05000
        assert answer["task"] == USB and copied["capacity"] == 2120
        assert answer["count"] == copied["count"] == (8 if i < 20 and i % 4 == 0 else 4)
    sequence = [r["event"] for r in rows if r["event"] in (LOG, RETURN, "BLACKBOX reply progress")]
    assert sequence == [LOG, "BLACKBOX reply progress", RETURN] * 21 + [LOG]


def check(rows: Rows, mode: str) -> None:
    prior = load_rows(EXPECTED)[-1]
    assert rows[0]["task"] == prior["next_task"] == PEER and rows[0]["entry"] == prior["pc"]
    assert len(rows) == {"frozen": 18, "tick": 23, "grid": 840}[mode]
    assert not any({"words", "value", "path", "digest", "payload_hex", "reply_hex", "sha256"} & r.keys() for r in rows)
    frozen = load_rows(EXPECTED.with_name("busy-frozen.ndjson.gz"))
    assert rows[:15] == frozen[:15] and rows[16] == frozen[16]
    assert [(r["handle"], r["operation"]) for r in rows[1:15]] == [
        (6, 69) if i in (2, 8) else (182, 90) for i in range(14)]
    assert all(r["event"] == "initial task supervisor reply" and r["status"] == 0 for r in rows[1:15])
    assert rows[15]["event"] == CLOCK and rows[16]["event"] == CALL
    assert rows[15]["pc"] == 0x19D93B0 and rows[16]["index"] == 14
    assert (rows[16]["budget"], rows[16]["resume"]) == (40000000, 0x1780A0C)
    assert (rows[16]["handle"], rows[16]["operation"]) == (6, 69)
    assert (rows[15]["base"], rows[15]["before"]) == (69458582, 555905700248)
    samples = matching(rows, CLOCK)
    assert len(samples) == (26 if mode == "grid" else 1)
    assert all(r["event"] != "idle clock delivery" for r in rows)
    assert len(matching(rows, CALL)) == min(len(samples), 5)
    for i, row in enumerate(samples):
        assert row["task"] == (PEER if i < 5 else USB) and row["mode"] == mode
        assert row["deadline"] - row["before"] == 4294
        assert (row["target"], row["timer"]) == (556017279204, 0x229F2840)
        if mode == "frozen":
            assert row["queued"] == 0 and row["now"] == row["before"] and row["base"] == row["counter"]
            assert rows[-1] == single(rows[-1:], "initial task supervisor reply", handle=6, operation=69, status=0)
            assert not matching(rows, SWITCH)
            return
        assert row["queued"] == 0x200EF360 and row["now"] >= row["deadline"]
        assert abs((row["now"] - row["before"]) * 1000000 - (row["counter"] - row["base"]) * 2**32) < 1000000
        index = rows.index(row)
        if row["task"] == USB:
            assert rows[index-5]["event"] == RETURN and rows[index-1]["entry"] == row["pc"] == 0x1780A28
        else:
            call = rows[index+1]
            assert call["event"] == CALL and call["task"] == row["task"] == PEER
            assert (call["index"], call["budget"]) == ((14, 11, 11, 11, 17)[i], 40000000)
            assert (call["operation"], call["handle"], call["resume"]) == (69, 6, 0x1780A0C)
        cut = index + (2 if row["task"] == PEER else 1)
        switch, resume, poll, post, blocked, wait = rows[cut:cut+6]
        assert switch["task"] == row["task"] and switch["next_task"] == resume["task"] == POLL
        assert (switch["handle"], switch["operation"]) == ((6, 69) if i < 5 else (414, 88))
        assert switch["state"] == 0 and poll["event"] == "modeled peripheral busy" and poll["index"] == 87170 + i
        assert (post["handle"], post["operation"], post["status"]) == (55, 70, 0)
        assert (blocked["task"], blocked["operation"], blocked["state"]) == (POLL, 153, 21)
        assert wait["event"] == WAIT and wait["handle"] == blocked["handle"] == 55 and wait["remaining_q32"] == 4294
    switches = matching(rows, SWITCH)
    starts = matching(rows, RESUME)
    assert len(starts) == len(switches) == (2 if mode == "tick" else 111)
    for start, switch in zip(starts, switches):
        assert start["task"] == switch["task"]
    for switch, start in zip(switches, starts[1:]):
        assert (switch["next_task"], switch["pc"]) == (start["task"], start["entry"])
    returns = matching(rows, SWITCH, next_task=PEER)
    assert len(returns) == (1 if mode == "tick" else 4)
    assert all(row["pc"] == frozen[-1]["resume"] and row["sp"] == 0x94C0 for row in returns)
    if mode == "tick":
        assert samples[0]["counter"] == 69458583 and switches[-1]["next_task"] == PEER
        return
    usb(rows)
    busy_retry(rows, dict(deadline=556017279204, record=0x229F2840), samples[0]["before"])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 3)
    for mode in MODES if len(sys.argv) == 1 else (sys.argv[1],):
        assert mode in MODES
        controls = [(CLOCK, key) for key in ("base", "deadline", "queued", "timer", "pc")] + [(CALL, "index"), (CALL, "budget")]
        if mode != "frozen":
            controls += [(SWITCH, "next_task"), (WAIT, "remaining_q32")]
        if mode == "grid":
            controls += [(LOG, "length"), (RETURN, "count"), (COPY, "stores"), (RESULT, "result")]
        verify(EXPECTED.with_name(f"busy-{mode}.ndjson.gz"), "BUSY_WORKER", partial(check, mode=mode),
               controls, sys.argv[2] if len(sys.argv) > 1 else None)
