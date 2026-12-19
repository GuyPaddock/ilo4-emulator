"""Check the cold USB continuation using the two archived event slices."""

import gzip
import json
from pathlib import Path


DIRECTORY = Path(__file__).resolve().parents[1] / "evidence" / "lifecycle"
RESUME = "partition resumed with verified initial mapping"


def select(rows, name):
    return [r for r in rows if r["event"] == name]


def captured():
    for name in ("syslog", "usb"):
        with gzip.open(DIRECTORY / f"health-provider-{name}.ndjson.gz", "rt") as stream:
            yield [json.loads(line) for line in stream]


def check_dispatches(previous, rows):
    """Join each application mapping to its task, local PC and the external clock sample."""
    dispatches = select(rows, RESUME)
    log = (DIRECTORY / "health-provider-usb.log").read_text().splitlines()
    counter = previous[-1]["counter"]
    for line, resumed in zip(log, dispatches, strict=True):
        label, partition, task, pc, sample = line.split()
        assert label == "USB_DISPATCH"
        assert (int(partition), int(task, 16), int(pc, 16)) == (
            resumed["partition"], resumed["task"], resumed["entry"])
        assert counter <= int(sample)
        counter = int(sample)
    return counter


def check_event_queue(previous, rows):
    # Reconstruct the number of pending calls from the previous checkpoint.
    old = select(previous, "event backlog checked")[-1]
    remaining = old["waiting"] + bool(old["request"])
    for r in previous[previous.index(old)+1:]:
        if r["event"] == "provider client send" and r["name"] == "iLOEvents":
            remaining += 1
    assert remaining == 12
    drained = False
    checks = 0
    active = {}
    for r in rows:
        event = r["event"]
        if event == "provider client send":
            assert r["name"] == "iLOEvents" and r["worker"] == old["worker"]
            remaining += 1
        elif event in ("provider event with endpoint transferred", "provider client reference",
                       "provider event without object"):
            assert r["rx"] == old["receive"] and r["tx"] not in active
            active[r["tx"]] = r["task"]
        elif event in ("provider client reply", "single descriptor event transfer"):
            assert r["receive"] == old["receive"] and r["task"] == old["worker"]
            if r["request"] in active:
                assert active.pop(r["request"]) == r["client"]
            remaining -= 1
        elif event == "event backlog checked":
            assert r["waiting"] + bool(r["request"]) == remaining
            drained |= remaining == 0
            checks += 1
    assert drained and checks == 57 and remaining == 5
    copy, = select(rows, "event reply in client context")
    i = rows.index(copy)
    reply, switch, snapshot, run, back, wait, resumed = rows[i+1:i+8]
    assert reply["event"] == "provider client reply" and reply["second"] == 1
    assert (reply["receive"], reply["request"]) == (copy["tx"], copy["rx"])
    assert switch["event"] == back["event"] == "native task switch"
    assert (switch["operation"], switch["state"], switch["priority"]) == (66, 0, 127)
    assert snapshot["event"] == "event backlog checked" and not snapshot["request"]
    assert run["event"] == resumed["event"] == RESUME
    assert reply["client"] == copy["client"] == switch["next_task"] == run["task"] == back["task"]
    assert wait["event"] == "task queued on endpoint" and wait["request"] == copy["rx"]
    assert (back["operation"], back["state"], back["priority"]) == (153, 21, 190)
    assert wait["selected"] == back["next_task"] == resumed["task"] == copy["task"]
    assert resumed["entry"] == switch["resume"]


def check_clients(rows):
    stats, = [r for r in select(rows, "cold network child scheduled") if r["name"] == "bb_nicstats"]
    log = None
    counts = []
    for r in rows:
        if r["event"] == "resumed client BLACKBOX delivery":
            assert log is None and r["task"] == stats["task"] and r["length"] == 4164
            log = r
        elif r["event"] == "resumed client BLACKBOX reply":
            assert log and r["worker"] == log["worker"] and r["task"] == log["task"]
            counts.append(r["count"])
            log = None
    assert not log and counts == [8] + [4] * 26
    uploads = select(rows, "PJFS request payload captured")
    assert [(r["size"], r["first"]) for r in uploads] == [(24, 24), (208, 208), (54, 54), (436, 180)]
    for r, transfer in zip(uploads[:2], select(rows, "PJFS payload verified on repost"), strict=True):
        assert (transfer["client"], transfer["size"]) == (r["task"], r["size"])
    assert len(select(rows, "PJFS client reply completed")) == 27
    for r in uploads[2:]:
        tail = rows[rows.index(r)+1:]
        prepared = select(tail, "partition 24 filesystem reply prepared")[0]
        assert prepared["command"] == 13 and prepared["first"] == r["size"]
        reply = select(tail, "PJFS client reply completed")[0]
        assert reply["task"] == r["task"] and reply["status"] == 0


def check_retry(before, rows):
    deadline, = select(rows, "provider endpoint queued at HEALTH deadline")
    assert deadline["deadline"] == before["health_deadline"]
    lookup, = [r for r in select(rows, "runtime resource lookup reply")
               if r["partition"] == 8 and r["name"] == "iLOService"]
    assert lookup["response_word"] == 138
    arm, = [r for r in select(rows, "initial task supervisor reply")
            if r["partition"] == 8 and r["operation"] == 70 and r["handle"] == 66]
    assert arm["status"] == 0 and rows.index(deadline) < rows.index(lookup) < rows.index(arm)
    switch, wait = rows[rows.index(arm)+1:rows.index(arm)+3]
    assert switch["event"] == "native task switch" and wait["event"] == "native peer timer wait"
    assert lookup["task"] == switch["task"] == wait["task"]
    assert (switch["state"], switch["operation"], switch["handle"], wait["handle"]) == (21, 153, 66, 66)
    assert wait["remaining_q32"] == 1 << 29
    after = rows[-1]
    assert after["event"] == "pending EEPROM clocks"
    for key in ("client", "worker", "ticker", "tick_deadline", "i2c_deadline"):
        assert before[key] == after[key]
    assert after["counter"] - before["counter"] == 109065
    assert before["health_deadline"] <= after["high_res"] < after["health_deadline"] < after["i2c_deadline"]
    assert after["health_deadline"] - before["health_deadline"] == wait["remaining_q32"]


def check_usb_continuation(previous, rows):
    pending, before = previous[-2:]
    assert pending["event"] == "USB register store pending"
    assert before["event"] == "pending EEPROM clocks"
    task = pending["task"]
    assert previous[-6]["event"] == RESUME and previous[-6]["task"] == task
    setup = previous[-4:-2]
    assert [(r["operation"], r["status"]) for r in setup] == [(79, 0), (78, 0)]
    first, second, operand = rows[:3]
    assert first["event"] == second["event"] == "USB store observed without hardware effect"
    assert all(first[k] == pending[k] for k in ("pc", "physical", "size", "value"))
    assert (second["pc"], second["physical"], second["size"], second["value"]) == (
        0x1a5f4, 0xc001000c, 4, 0xffff01ff)
    assert operand["event"] == "USB wait operand" and operand["name"] == "IODUSB"
    assert first["task"] == second["task"] == operand["task"] == task
    assert setup[0]["handle"] == setup[1]["handle"] == operand["handle"]
    assert len({operand[k] for k in ("slot", "target", "driver")}) == 3
    switch, queued, run = rows[3:6]
    assert switch["event"] == "native task switch" and run["event"] == RESUME
    assert queued["event"] == "USB interrupt task queued on driver"
    assert switch["task"] == queued["task"] == task and queued["target"] == operand["target"]
    assert switch["handle"] == queued["handle"] == operand["handle"]
    assert (switch["operation"], switch["state"], switch["priority"]) == (153, 21, 199)
    assert queued["selected"] == switch["next_task"] == run["task"]
    read, = select(rows, "modeled USB control read")
    write, = select(rows, "modeled USB control store")
    assert read["task"] == write["task"] == run["task"]
    assert read["physical"] == write["physical"] == 0xc0010014 and read["value"] == 0
    assert write["value"] == read["value"] | 0x800
    view, = select(rows, "USB large view verified")
    assert view["task"] == run["task"] and (view["physical"], view["pages"]) == (0x83000000, 4096)
    rtc, linked = rows[-3:-1]
    assert linked["event"] == "USB interrupt wait still linked" and linked["control"] == write["value"]
    for key in ("task", "request", "target"):
        assert linked[key] == queued[key]
    rtc_worker, = [r for r in select(rows, "cold startup peer scheduled") if r["name"] == "rtc_evt"]
    assert rtc["event"] == "RTC register read pending" and rtc["task"] == rtc_worker["task"]
    assert (rtc["pc"], rtc["physical"], rtc["size"]) == (0x11704, 0x80200070, 4)
    assert len(rows) == 3621 and len(select(rows, RESUME)) == 405
    assert check_dispatches(previous, rows) == rows[-1]["counter"]
    check_event_queue(previous, rows)
    check_clients(rows)
    check_retry(before, rows)
    print("Verified USB wait, 405 dispatches, priority handoff and HEALTH retry through the RTC read.")


if __name__ == "__main__":
    check_usb_continuation(*captured())
