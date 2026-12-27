"""Link a pending log, three scheduled transfers, modeled resampling and engine lookup."""

import sys

from check_busy_worker import CLOCK, LOG, RETURN, USB, WAIT
from check_fan_deadline import after_retry
from check_listener_peer import EXPECTED as PRIOR, RESUME, SWITCH
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, single

EXPECTED = PRIOR.with_name("usb-repoll.ndjson.gz")
MONITOR, PJFS, ENGINE = 0x24082000, 0x22D3F000, 0x2247C000
SEND = "svcsILO filesystem request"
HEADER = "svcsILO filesystem header and path delivered"
PREPARE = "partition 25 filesystem reply prepared"
COMPLETE = "PJFS client reply completed"
SAMPLE = "modeled peripheral resample"
LOOKUP = "runtime resource lookup reply"
END = "engine service acquired"


def monitor(rows: Rows) -> None:
    prior = load_rows(PRIOR.with_name("perstat.ndjson.gz"))
    launch = single(prior, "provider activation request", task=0x240BC000, child=MONITOR, handle=303)
    created, activated = matching(prior, "provider task operation completed", child=MONITOR, handle=303)
    assert created["operation"] == 24 and activated["operation"] == 54 and activated["state"] == 0
    assert prior.index(created) < prior.index(launch) < prior.index(activated)
    assert (launch["priority"], launch["entry"], launch["name"]) == (127, 0x1DD68, "license_event_mon")
    selected = matching(rows, SWITCH, next_task=MONITOR)
    positions = {id(row): i for i, row in enumerate(rows)}
    assert len(selected) == 4
    for switch in selected:
        assert launch["bottom"] <= switch["sp"] <= launch["top"]
    calls = [r for r in rows if r["event"] in (SEND, HEADER, PREPARE, COMPLETE)]
    assert [r["event"] for r in calls] == [SEND, HEADER, PREPARE, COMPLETE] * 3
    for i, (cmd, path_bytes, capacity) in enumerate(((8, 24, 0), (12, 0, 68), (9, 0, 0))):
        send, header, prepare, reply = calls[4*i:4*i+4]
        switch = rows[positions[id(send)] + 1]
        assert switch["event"] == SWITCH and switch["task"] == MONITOR and switch["state"] == 21
        assert (switch["handle"], switch["operation"], switch["next_task"]) == (50, 152, header["selected"])
        assert send["command"] == prepare["command"] == cmd
        assert send["task"] == header["client"] == reply["task"] == MONITOR
        assert header["worker"] == prepare["task"] == reply["worker"] == PJFS
        assert header["receive_request"] == 0x22D488C0
        assert send["descriptor"] == header["descriptor"]
        assert launch["bottom"] <= send["descriptor"] <= launch["top"] - 48
        assert (header["header_bytes"], header["path_bytes"]) == (72, path_bytes)
        assert reply["first_bytes"] == 16 and reply["status"] == 0
        assert send["reply_capacity"] == reply["second_bytes"] == capacity
        assert positions[id(selected[i])] < positions[id(send)] < positions[id(reply)] < positions[id(selected[i+1])]
    single(rows, WAIT, task=MONITOR, handle=319, remaining_q32=0x7FFFFFFF)


def check(rows: Rows) -> None:
    prior = load_rows(PRIOR.with_name("busy-grid.ndjson.gz"))
    assert len(rows) == 1047 and rows[0]["task"] == prior[-2]["next_task"] == 0x22A28000
    assert rows[0]["entry"] == prior[-2]["pc"]
    forbidden = {"path", "digest", "sha256", "payload_hex", "reply_hex", "first", "second", "third", "fourth"}
    assert not any(forbidden & r.keys() for r in rows)
    single(rows, "HEALTH service lookup result", task=rows[0]["task"], name="pwrmgr_api", result=138)
    assert after_retry(rows, prior[-1]) == 556176197289
    pending = matching(prior, LOG)[-1]
    assert (pending["request"], pending["receive"]) == (0x23241300, 0x24C0F240)
    chain = [pending] + [r for r in rows if r["event"] in (LOG, RETURN, CLOCK)]
    assert [r["event"] for r in chain] == [LOG, RETURN, CLOCK] * 37
    for call, reply, sample in zip(chain[::3], chain[1::3], chain[2::3]):
        assert call["request"] == reply["request"] == pending["request"]
        assert call["receive"] == reply["receive"] == pending["receive"]
        assert call["worker"] == reply["worker"] == 0x24C05000
        assert call["task"] == reply["task"] == sample["task"] == USB
        assert reply["resume"] == sample["pc"] == 0x1780A28
    pending_switch = prior[-2]
    for row in rows:
        if row["event"] == SWITCH:
            assert pending_switch is None
            pending_switch = row
        elif row["event"] == RESUME and pending_switch:
            assert row["task"] == pending_switch["next_task"] and row["entry"] == pending_switch["pc"]
            pending_switch = None
    assert pending_switch is None
    monitor(rows)
    samples = matching(rows, SAMPLE)
    assert [(r["task"], r["pc"], r["physical"], r["width"], r["sample"]) for r in samples] == [
        (0x227D6000, 0x1B9A4, 0xC0000304, 1, 2), (USB, 0x1D3C8, 0xC0010014, 4, 0x800),
        (USB, 0x3803C, 0x80200070, 4, 0)]
    media = single(rows, WAIT, task=0x227D6000, handle=57, remaining_q32=429496729)
    assert rows.index(samples[0]) < rows.index(media) < rows.index(samples[1])
    switch, wait, resume, lookup, reply, end = rows[-6:]
    assert switch == single(rows, SWITCH, task=USB, next_task=ENGINE, handle=61, operation=153)
    assert wait == single(rows, WAIT, task=USB, handle=61, remaining_q32=4 << 32)
    assert resume["event"] == RESUME and resume["task"] == ENGINE and resume["entry"] == switch["pc"]
    dvi = load_rows(PRIOR.with_name("dvi-services.ndjson.gz"))
    old = single(dvi, LOOKUP, task=ENGINE, name="webconfig", response_word=138)
    blocked = single(dvi, SWITCH, task=ENGINE, priority=120, operation=153, handle=208)
    assert blocked["resume"] == resume["entry"]
    single(load_rows(PRIOR.with_name("listener-clock.ndjson.gz")), "webconfig registration reply",
           task=0x25759000, response_word=0, transferred=1)
    assert lookup == single(rows, LOOKUP, task=ENGINE, name="webconfig", response_word=0)
    assert old["descriptor"] == lookup["descriptor"] == reply["r3"]
    assert lookup["target"] == 0x2637FE00 and lookup["handle"] == end["handle"] == 210
    assert (reply["handle"], reply["operation"], reply["status"]) == (5, 152, 0)
    assert end["event"] == END and end["task"] == ENGINE and end["resume"] == reply["resume"]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESUME, "entry"), (RETURN, "request"), (CLOCK, "before"), (CLOCK, "target"),
                (HEADER, "receive_request"), (SEND, "descriptor"), (COMPLETE, "second_bytes"),
                (SAMPLE, "sample"), (SAMPLE, "width"), (END, "handle")]
    verify(EXPECTED, "USB_REPOLL", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
