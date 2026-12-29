"""Check the scheduled IODSES wait and both iLOService worker handoffs."""

import sys

from check_peci_clients_trace import check_schedule, verify
from check_power_wake import EXPECTED as WAKE
from check_thermal_workers_trace import RESUME, SWITCH, Rows, load_rows, matching, ordered, single

MONITOR, CHILD, GPIO = 0x23983000, 0x23978000, 0x23240000
FIRST, SECOND = 0x2408D000, 0x24088000
READ = "modeled monitor read"
STORE = "monitor board store"
WAIT = "power state device wait"
REFERENCE = "provider client reference"
PAIR = "iLOService paired and queued receives"
COPY = "native single-page service copy"
FILE = "svcsILO filesystem header and path delivered"
DONE = "power child GPIO completion"
SELECTOR = "power selector after monitor wait"
EXPECTED = WAKE.with_name("power-monitor.ndjson.gz")


def check(rows: Rows) -> None:
    previous = load_rows(WAKE)[-1]
    assert len(rows) == 200 and len(matching(rows, RESUME)) == 33
    assert rows[0]["task"] == previous["next_task"] == CHILD and rows[0]["entry"] == previous["pc"]
    check_schedule(rows, CHILD, 30, pending=True)
    assert not any("clock" in row["event"] for row in rows)
    initial = single(rows, READ, task=MONITOR, physical=0x80200070, size=4, sample=0, pc=0x21230)
    clear, enable = matching(rows, STORE)
    assert [(r["pc"], r["physical"], r["modeled_enable"]) for r in (clear, enable)] == [
        (0x1DD68, 0x80200070, None), (0x1DDD0, 0x80200074, 0x400303)]
    for store in (clear, enable):
        assert (store["task"], store["size"], store["sample"], store["modeled_status"]) == (MONITOR, 4, 0x400303, 0)
    configured = single(rows, "initial task supervisor reply", operation=79, handle=76, status=0, r3=0xFFFFFFFF)
    switch = single(rows, SWITCH, task=MONITOR, operation=153, handle=76, state=21, priority=127, next_task=FIRST)
    wait = single(rows, WAIT, task=MONITOR, driver=0x200F3CFC, target=0x221BFA40, selected=FIRST, request=0x2398D040)
    assert not any(r.get("next_task") == MONITOR for r in rows[rows.index(wait)+1:])
    refs = matching(rows, REFERENCE)
    assert [(r["object_link"], r["previous_total"], r["new_total"]) for r in refs] == [
        (MONITOR, 415, 416), (0x2397E000, 416, 417)]
    assert all(r["kind"] == 6 and r["worker"] == 0x240B3000 for r in refs)
    pairs = matching(rows, PAIR)
    assert [(r["paired"], r["queued"], r["selected"]) for r in pairs] == [
        (0x240BB380, 0x240BB340, 0x23990000), (0x240BB340, 0x240BB380, SECOND)]
    assert pairs[0]["client"] == pairs[1]["client"] == 0x2398D940
    files = matching(rows, FILE)
    assert [r["client"] for r in files] == [FIRST, FIRST, FIRST, SECOND]
    assert all(r["header_bytes"] == 72 and r["worker"] == 0x22D3F000 for r in files)
    assert rows[-1] == files[-1] and files[-1]["descriptor"] == 0xEAC84
    ordered(rows, initial, clear, configured, pairs[0], refs[0], enable, switch, wait, files[0], refs[1])
    copies = [r for r in matching(rows, COPY) if GPIO in (r["task"], r["worker"])]
    assert [(r["task"], r["worker"], r["length"]) for r in copies] == [(CHILD, GPIO, 12), (GPIO, CHILD, 515)] * 3
    done = matching(rows, DONE)
    assert [(r["ordinal"], r["sample"]) for r in done] == [(0, 0), (1, 27), (2, 27)]
    accesses = [r for r in rows if r["event"] in ("power child GPIO read", "power child GPIO store")]
    assert [(r["pc"], r["sample"]) for r in accesses] == [(0x10AFC, 0), (0x10B1C, 27), (0x10AFC, 27)]
    assert all(r["physical"] == 0xD1000007 for r in accesses)
    for index, record in enumerate(done):
        send, reply = copies[2*index:2*index+2]
        assert send["tx"] == reply["rx"] == pairs[0]["client"] and send["rx"] == reply["tx"]
    selector = single(rows, SELECTOR, task=CHILD, sample=0)
    ordered(rows, files[2], accesses[0], done[0], accesses[1], done[1], selector, accesses[2], done[2], pairs[1], files[3])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESUME, "entry"), (READ, "sample"), (STORE, "physical"), (STORE, "sample"),
                (WAIT, "driver"), (WAIT, "request"), (REFERENCE, "object_link"), (PAIR, "paired"),
                (FILE, "worker"), (DONE, "sample"), (SELECTOR, "sample"), ("power child GPIO store", "sample")]
    verify(EXPECTED, "POWER_MONITOR", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
