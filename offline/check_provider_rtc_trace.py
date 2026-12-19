"""Reconcile both RTC inputs against the last USB checkpoint and the task switches."""

import gzip
import json
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parents[1] / "evidence" / "lifecycle"
RESUME = "partition resumed with verified initial mapping"


def read_trace(name):
    with gzip.open(DIRECTORY / f"health-provider-{name}.ndjson.gz", "rt") as stream:
        return [json.loads(line) for line in stream]


def select(rows, label):
    return [r for r in rows if r["event"] == label]


def check_dispatches(rows, bit, counter):
    dispatches = select(rows, RESUME)
    log = (DIRECTORY / f"health-provider-rtc-{bit}.log").read_text().splitlines()
    assert len(dispatches) == (35, 26)[bit]
    start = 0
    same_task = 0
    for line, resumed in zip(log, dispatches, strict=True):
        name, partition, task, entry, value = line.split()
        assert name == "RTC_DISPATCH"
        assert (int(partition), int(task, 16), int(entry, 16)) == (
            resumed["partition"], resumed["task"], resumed["entry"])
        index = rows.index(resumed, start)
        turn = rows[start:index]
        switches = select(turn, "native task switch") + select(turn, "native same-task restart")
        if switches:
            switch, = switches
            assert resumed["task"] == switch["next_task"]
        else:
            # Completed PJFS replies and reposts can yield to the harness without a switch.
            assert start and resumed["partition"] == 12 and resumed["task"] == rows[start - 1]["task"]
            assert turn[-1]["event"].startswith(("PJFS client reply completed", "PJFS repost delivered"))
            same_task += 1
        start = index + 1
        assert counter <= int(value)
        counter = int(value)
    assert same_task == 5 and counter == rows[-1]["counter"]


def check_selector(pending, rows, bit):
    first = rows[0]
    second, = select(rows, "shared selector read")
    assert pending["event"] == "RTC register read pending" and pending["size"] == 4
    assert first["event"] == "modeled RTC selector"
    assert first["task"] == pending["task"] and first["pc"] == pending["pc"] == 0x11704
    assert first["physical"] == second["physical"] == pending["physical"] == 0x80200070
    assert second["pc"] == 0x21230 and second["value"] == first["value"] == bit << 24
    assert any(e["partition"] == 20 and e["task"] == second["task"] for e in select(rows, RESUME))
    worker = [r for r in rows if r.get("task") == first["task"]]
    flags = select(worker, "RTC worker flags")
    updates = [(0x11698, 0, 1), (0x116d4, 1, 1)] if bit else [
        (0x11698, 0, 2), (0x116d4, 2, 2), (0x116d4, 2, 2), (0x11698, 2, 6)]
    assert [(r["pc"], r["before"], r["after"]) for r in flags] == updates
    if bit:
        lookup, = select(worker, "runtime resource lookup reply")
        assert (lookup["name"], lookup["response_word"]) == ("iLOService", 138)
        timer, = select(worker, "native peer timer wait")
        assert timer["handle"] == 90 and timer["remaining_q32"] == 1 << 29
    else:
        send, = select(worker, "provider client send")
        assert send["name"] == "iLOEvents" and send["depth"] == 6
    calls = [r for r in select(rows, "runtime resource lookup reply") if r["task"] == second["task"]]
    view, = [r for r in calls if r["name"] == "MR80108"]
    assert view["response_word"] == 0 and view["handle"] == 65 - bit
    copies = select(rows, "native single-page service copy")
    if bit:
        assert not copies and all(r["name"] != "romfuncs_service" for r in calls)
    else:
        service, = [r for r in calls if r["name"] == "romfuncs_service"]
        assert (service["handle"], service["response_word"]) == (64, 0)
        tx, rx = copies
        assert tx["task"] == rx["worker"] == second["task"]
        assert tx["worker"] == rx["task"] and tx["tx"] == rx["rx"] and tx["rx"] == rx["tx"]
        assert [(r["length"], r["advance"], r["reply"]) for r in copies] == [(4, 32, 0), (4, 16, 1)]
        sample, = select(rows, "synthetic xeplat register read")
        assert sample["task"] == tx["worker"] and sample["physical"] == 0xc00000a0
        assert rows.index(tx) < rows.index(sample) < rows.index(rx) < rows.index(view)
    return view["target"]


def check_continuation(previous, rows, bit):
    pending, linked, before = previous[-3:]
    assert len(rows) == (221, 166)[bit]
    assert rows[-2] == linked and linked["event"] == "USB interrupt wait still linked"
    after = rows[-1]
    assert after["event"] == before["event"] == "pending EEPROM clocks"
    for key in ("client", "worker", "ticker", "tick_deadline", "i2c_deadline", "health_deadline"):
        assert after[key] == before[key]
    assert after["counter"] - before["counter"] == 5935
    assert before["high_res"] < after["high_res"] < after["health_deadline"] < after["i2c_deadline"]
    check_dispatches(rows, bit, before["counter"])
    sent, = select(rows, "rtc_service registration submitted")
    published, = select(rows, "rtc_service registration reply")
    assert sent["task"] == published["task"] != pending["task"]
    assert published["cursor"] == sent["descriptor"] + 32
    assert published["response_word"] == 0 and published["transferred"] == 1
    end = rows[-3]
    assert end["event"] == "runtime resource lookup reply"
    assert (end["partition"], end["name"], end["response_word"]) == (40, "NetworkService", 138)
    assert not any(r.get("partition") == 8 for r in rows)
    return check_selector(pending, rows, bit)


if __name__ == "__main__":
    previous = read_trace("usb")
    low, high = [read_trace(f"rtc-{bit}") for bit in (0, 1)]
    assert check_continuation(previous, low, 0) == check_continuation(previous, high, 1)
    assert low[-2:] == high[-2:]
    print("Both RTC branches agree on the region target, outstanding waits and final clocks.")
