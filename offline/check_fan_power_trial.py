"""Verify both HEALTH power clients from the pending timer through the fan release."""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys

from check_fan_deadline import FAN, TIMER
from check_power_registration import API, CLOCK, EXPECTED as REGISTRATION, LAUNCH, LINK, SAMPLE
from check_thermal_workers_trace import RESUME, load_rows, matching, ordered, single

PARENT = 0x22A28000
LOOKUP = "runtime resource lookup reply"
RESULT = "HEALTH service lookup result"
COPY = "power API copy"
STEP = "fan semaphore transition"
STATE = "power selector return"
SLEEP = "fan sleep argument"
WAIT = "native peer timer wait"
SWITCH = "native task switch"
RETURN = "initial task supervisor reply"


def check(rows, bit, link, timer):
    assert len(rows) == 1465 and len(matching(rows, RESUME)) == 55
    assert [r["matches"] for r in matching(rows, SAMPLE)] == [1] * 55
    assert len(matching(rows, "power manager BLACKBOX delivery", task=0x23972000, handle=282, length=4164)) == 5
    single(rows, "provider client reference", task=0x23972000, handle=421, kind=2)
    clocks = matching(rows, CLOCK)
    assert len(clocks) == 26
    assert all(a["now"] < b["now"] for a, b in zip(clocks, clocks[1:]))
    assert clocks[-2]["now"] < timer["deadline"] <= clocks[-1]["now"] == 557628016494
    assert not any(FAN in (r.get("task"), r.get("next_task"), r.get("selected"))
                   for r in rows[:rows.index(clocks[-1])])
    wake = single(rows, SWITCH, task=0x2264B000, next_task=FAN)
    selector = single(rows, "power selector after monitor wait", task=API, sample=bit << 24)
    calls = matching(rows, STATE)
    assert len(calls) == 2
    assert [r["physical"] for r in matching(rows, "shared selector read")] == [0x80200070] * 2
    copies = matching(rows, COPY)
    assert len(copies) == 4
    queue = single(rows, "HEALTH power request queued", task=PARENT, handle=414, server=link["server"])
    assert queue["request"] == copies[2]["tx"]
    for i, task in enumerate((FAN, PARENT)):
        lookup = single(rows, LOOKUP, task=task, name="pwrmgr_api", response_word=0)
        assert (lookup["previous_total"], lookup["handle"], lookup["new_total"]) == (412+i, 413+i, 413+i)
        received = single(rows, RESULT, task=task, name="pwrmgr_api", pointer=0x838BC, result=0)
        sent, reply = copies[2*i:2*i+2]
        assert sent["sender"] == reply["receiver"] == task
        assert sent["receiver"] == reply["sender"] == API
        assert (sent["tx"], sent["rx"]) == (reply["rx"], reply["tx"])
        assert sent["reference"] == reply["reference"] == lookup["reference"]
        assert sent["endpoint"] == reply["endpoint"] == lookup["target"] == link["endpoint"]
        assert sent["peer"] == reply["peer"] == link["server"]
        assert (sent["command"], sent["length"], sent["stores"]) == (1, 484, 121)
        assert (reply["status"], reply["state"], reply["length"], reply["stores"]) == (0, bit, 1096, 274)
        call = calls[i]
        assert (call["task"], call["pc"], call["caller"], call["result"]) == (API, 0x21248, 0x1A4A0, bit)
        ordered(rows, clocks[-1], wake, lookup, received, sent, call, reply)
    ordered(rows, copies[0], queue, selector, copies[1], copies[2], copies[3])
    result = single(rows, "fan power reply", task=FAN, transport=0, status=0, state=bit)
    test = single(rows, "fan power comparison", task=FAN, status=0, state=bit)
    owned, released = matching(rows, STEP)
    assert owned["record"] == released["record"] == 0x22A27840
    assert owned["mode"] == released["mode"] == 3 - bit
    assert (owned["pc"], owned["depth"], owned["owner"]) == (0x3942C, 1, FAN)
    assert (released["pc"], released["depth"], released["owner"]) == (0x3944C, 0, 0)
    site = single(rows, "HEALTH fan output or release site")
    assert site["pc"] == 0x3942C
    release = single(rows, RETURN, partition=8, operation=88, handle=87, status=0)
    sleep = single(rows, SLEEP, task=FAN, pc=0x39458, microseconds=2000000)
    arm = single(rows, RETURN, partition=8, operation=70, handle=TIMER, status=0)
    block = single(rows, SWITCH, task=FAN, operation=153, handle=TIMER, state=21)
    wait = single(rows, WAIT, task=FAN, handle=TIMER, record=timer["record"])
    assert wait is rows[-1] and wait["now"] == clocks[-1]["now"]
    assert wait["deadline"] - wait["now"] == wait["remaining_q32"] == 2 << 32
    ordered(rows, copies[3], result, test, owned, site, release, released, sleep, arm, block, wait)


def compare(low, high):
    changes = Counter()
    for a, b in zip(low, high, strict=True):
        assert a.keys() == b.keys()
        changes.update((a["event"], k) for k in a if a[k] != b[k])
    assert changes == {("power selector after monitor wait", "sample"): 1, (STATE, "result"): 2,
                       (COPY, "state"): 2, ("fan power reply", "state"): 1,
                       ("fan power comparison", "state"): 1, (STEP, "mode"): 2}


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 3)
    launch, registration = load_rows(LAUNCH), load_rows(REGISTRATION)
    link = single(registration, LINK)
    timer = single(load_rows(LAUNCH.with_name("power-wake.ndjson.gz")), "timer blocked into idle",
                   task=FAN, handle=TIMER)
    low, high = (load_rows(LAUNCH.with_name(f"fan-power-{name}.ndjson.gz")) for name in ("trial", "high"))
    for bit, rows in enumerate((low, high)):
        check(rows, bit, link, timer)
        if len(sys.argv) == 3:
            with Path(sys.argv[bit+1]).open() as log:
                turns = [json.loads(line[15:]) for line in log if line.startswith("POWER_API_TURN ")]
            assert len(turns) == 147
            for part, expected in ((turns[:48], launch), (turns[48:92], registration), (turns[92:], rows)):
                assert [r for turn in part for r in turn] == expected
    compare(low, high)
    for event, key in ((SAMPLE, "matches"), (RESULT, "result"), (COPY, "reference"), (COPY, "stores"),
                       (STATE, "result"), (STEP, "owner"), (SLEEP, "microseconds"), (WAIT, "deadline")):
        altered = deepcopy(low)
        matching(altered, event, **(dict(task=FAN) if event == WAIT else {}))[0][key] ^= 1
        try:
            check(altered, 0, link, timer)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    print("Checked both HEALTH power exchanges, nine selector differences and eight negative controls.")
