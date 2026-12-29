"""Verify the power API task launch separately from service publication."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_monitor_trace import EXPECTED as MONITOR
from check_thermal_workers_trace import RESUME, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = MONITOR.with_name("power-api-trial.ndjson.gz")
SAMPLE = "power API directory sample"
API, PARENT = 0x23975000, 0x23990000
SEND = "provider client send"
PAGE = "power measurement shared page"
START = "cold startup peer scheduled"
CLOCK = "idle clock delivery"


def check(rows: Rows):
    assert len(rows) == 528
    resumes = matching(rows, RESUME)
    samples = matching(rows, SAMPLE)
    assert len(resumes) == len(samples) == 48
    previous = load_rows(MONITOR)
    assert resumes[0]["task"] == previous[-1]["selected"]
    for i, row in enumerate(rows):
        if row["event"] == RESUME:
            sample = rows[i+1]
            assert sample["event"] == SAMPLE and sample["task"] == row["task"] and sample["matches"] == 0
    clocks = matching(rows, CLOCK)
    assert [r["counter"] for r in clocks] == [69834581, 69835581, 69835582, 69836582]
    assert clocks[-1]["now"] == 557529197886
    returned = single(rows, "power startup site", task=PARENT, pc=0x10660)
    launch = single(rows, START, name="pwrmgr_api", task=API, handle=175, entry=0x10070)
    selected = single(rows, SWITCH, task=PARENT, next_task=API, pc=0x10070, priority=127)
    ran = single(rows, RESUME, task=API, partition=20, entry=0x10070)
    binding = single(rows, "client shares provider reference", task=API, original_task=PARENT,
                     name="iLOEvents", handle=58)
    blocked = single(rows, SWITCH, task=API, handle=58, operation=152, state=21, next_task=0x23972000)
    queued = single(rows, SEND, task=API, name="iLOEvents", handle=58, depth=1, peer=127)
    assert binding["worker"] == queued["worker"] == 0x240B1000 and binding["server"] == queued["server"]
    beacon = single(rows, "runtime resource lookup reply", task=0x23966000, name="beaconService",
                    handle=236, response_word=0)
    first, second = matching(rows, PAGE)
    assert [(r["task"], r["local"], r["physical"]) for r in (first, second)] == [
        (0x23972000, 0x106000, 0x67FE3000), (0x23972000, 0x107000, 0x67FE4000)]
    ordered(rows, clocks[-1], returned, launch, selected, ran, binding, blocked, queued, beacon, first, second)
    assert rows[-1]["event"] == "power manager BLACKBOX delivery" and rows[-1]["length"] == 4164


if __name__ == "__main__":
    cold = len(sys.argv) == 3 and sys.argv[1] == "--cold"
    assert __debug__ and (cold or len(sys.argv) in (1, 2))
    rows = load_rows(EXPECTED)
    if cold:
        with Path(sys.argv[2]).open() as stream:
            actual, = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("POWER_API ")]
        assert actual == rows
    elif len(sys.argv) == 2:
        lines = Path(sys.argv[1]).read_text().splitlines()
        turns = [json.loads(line.split(" ", 1)[1]) for line in lines if line.startswith("POWER_API_TURN ")]
        assert len(turns) == 48 and [r for turn in turns for r in turn] == rows
        assert "POWER_API_PENDING 0x23966000 236 0x2398c880 0x249f5b00" in lines
    check(rows)
    for event, key, fields in [(SAMPLE, "matches", {}), (START, "entry", dict(task=API)),
                               (SWITCH, "operation", dict(task=API)), (SEND, "depth", dict(task=API)),
                               (PAGE, "physical", {}), (CLOCK, "counter", {})]:
        mutated = deepcopy(rows)
        matching(mutated, event, **fields)[0][key] ^= 1
        try:
            check(mutated)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    print("Matched 528 power API events, 48 directory samples and six negative controls.")
