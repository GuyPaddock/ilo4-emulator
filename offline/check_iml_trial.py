"""Cross-check HEALTH startup completion, message delivery and an outstanding fan timer."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_fan_power_trial import FAN, PARENT, RESUME, SWITCH, TIMER, WAIT
from check_health_queue_trial import EXPECTED as PREFIX, LINK
from check_second_log import EXPECTED as SECOND_LOG, PUBLISH
from check_thermal_workers_trace import load_rows, matching, ordered, single

IML = 0x229C7000
LED = 0x23609000
SERVICE = 0x229DB000
GPIO = 0x23240000
MONITOR = 0x229C0000
COPIED = "IML record copied"
SPLIT = "HEALTH split reference allocation"
LED_COPY = "HEALTH LED copy"
DEADLINE = "fan wait during peer dispatch"
SAMPLE = "modeled HEALTH GPIO read"
FYI = "shared boot FYI page mapped"


def check_monitor(rows: list[dict]) -> None:
    producer = single(load_rows(SECOND_LOG), PUBLISH, name="lcq_health")
    assert producer["after"] == "f46febf8ac8b357f8d73348e373bcf00d4c9d22d29255309b6bcd8a8ceb6ced3"
    binding = single(rows, "log queue client mapping", name="lcq_health", task=IML, ready=646,
                     physical=producer["physical"], handles=[237, 238, 242], matches_second_publication=True)
    call = single(rows, "HEALTH child first call", child=IML, pc=0x1C156A4, r0=0)
    assert call["r1"] == call["sp"] == 0x200CB0
    stores = matching(rows, "IML log queue store", task=IML)
    assert [r["offset"] for r in stores] == [32, 4, 56, 4, 60]
    first, second = matching(rows, COPIED, task=IML, length=512, dst=call["sp"])
    assert [first["src"], second["src"]] == [binding["local"] + i for i in (72, 584)]
    wait = single(rows, "IML log queue wait", task=IML, target=binding["targets"][2], selected=PARENT)
    ordered(rows, call, binding, *stores[:2], first, *stores[2:4], second, stores[4], wait)


def check_startup(rows: list[dict]) -> None:
    for task, handle, priority in ((IML, 628, 128), (0x229C4000, 649, 127),
                                   (0x229C2000, 667, 127), (MONITOR, 684, 127)):
        delivery = single(rows, "HEALTH handler delivery", child=task, handle=handle)
        active = single(rows, "HEALTH child activated", child=task, priority=priority)
        entry = single(rows, "HEALTH child entered", child=task, pc=delivery["entry"])
        ordered(rows, delivery, active, entry, single(rows, "HEALTH child first call", child=task))
    sleep = single(rows, SWITCH, task=PARENT, operation=98, handle=4, state=5, next_task=0x229C2000)
    split = single(rows, SPLIT, index=10, handles=[693, 694, 695, 696])
    transfer = single(rows, "HEALTH handler delivery", child=MONITOR, parent=0x229C2000)
    leaf = split["leaf"]
    assert leaf % 4096 == 0 and split["previous_slot"] % 4096 == 4032
    assert [r["reference"] for r in transfer["transfers"]] == [split["previous_slot"], leaf, leaf+64, leaf+128]
    for name, task, source, view, start, stores in (
        ("USERDEF_TEMP_THRES_ALERT", 0x229C2000, 701, 702, 0x20940C, 519),
        ("LIBSYSINFO_SRV", 0x2614F000, 137, 257, 0xF20C, 647),
    ):
        mapped = single(rows, "service queue view", task=task, source=source, handle=view)
        clear = single(rows, "service queue cleared", task=task, start=start, end=start+4*stores, stores=stores)
        reply = single(rows, "service queue registration reply", task=task, name=name+"_queue", response_word=0)
        ordered(rows, sleep, split, transfer, mapped, clear, reply)
    single(rows, "threshold service published", slot=250, handle=708)
    single(rows, "partition 45 modeled board read", physical=0xC000000C, size=2, sample=4)
    single(rows, "provider client reference", kind=6, previous_total=428, new_total=429, object_link=0x26134000)


def check_led(rows: list[dict], sample: int) -> None:
    service = single(load_rows(PREFIX), LINK, name="HEALTH")
    lookup = single(rows, "runtime resource lookup reply", name="HEALTH", task=LED, handle=219,
                    response_word=0, target=service["endpoint"])
    calls = matching(rows, LED_COPY)
    assert len(calls) == 4
    sequence = [lookup]
    for i in range(2):
        request, reply = calls[2*i:2*i+2]
        for r, sender, receiver, length in ((request, LED, SERVICE, 1092), (reply, SERVICE, LED, 1100)):
            assert (r["sender"], r["receiver"], r["length"], 4*r["stores"]) == (sender, receiver, length, length)
            assert (r["endpoint"], r["peer"], r["reference"]) == (service["endpoint"], service["server"], lookup["reference"])
        assert (request["tx"], request["rx"]) == (reply["rx"], reply["tx"])
        read = matching(rows, SAMPLE, sample=sample, physical=0xD1000038, task=GPIO)[i]
        posted = matching(rows, "HEALTH GPIO request", task=SERVICE, command=0xCE1, offset=56)[i]
        done = matching(rows, "HEALTH GPIO reply", task=GPIO, sample=sample)[i]
        sequence.extend((request, posted, read, done, reply))
    ordered(rows, *sequence)


def check(rows: list[dict], sample: int) -> None:
    assert len(rows) == (5448 if sample == 0 else 5450)
    resumed = matching(rows, RESUME)
    assert len(resumed) == 314 and all(r["task"] != FAN for r in resumed)
    check_monitor(rows)
    check_startup(rows)
    check_led(rows, sample)
    prior = single(load_rows(PREFIX.with_name("fan-power-trial.ndjson.gz")), WAIT, task=FAN, handle=TIMER)
    clocks = matching(rows, "idle clock delivery")
    assert len(clocks) == 216 and all(a["now"] < b["now"] for a, b in zip(clocks, clocks[1:]))
    wait = single(rows, DEADLINE, task=FAN, timer=prior["record"], deadline=prior["deadline"], now=clocks[-1]["now"])
    assert wait["remaining_q32"] == prior["deadline"] - wait["now"] == 7756616448
    assert wait is rows[-3] and rows[-2]["next_task"] == 0x2247C000


def compare(low: list[dict], high: list[dict]) -> None:
    """Account for all recorded differences between the two synthetic GPIO inputs."""
    copy = deepcopy(high)
    extra = [r for r in copy if r["event"] == FYI and r.get("task") == SERVICE and r["first_read"] in (4, 1376)]
    assert [r["first_read"] for r in extra] == [4, 1376]
    for r in extra:
        copy.remove(r)
    for a, b in zip(low, copy, strict=True):
        if a == b:
            continue
        if a["event"] in (SAMPLE, "HEALTH GPIO reply"):
            assert b["sample"] == 255
            b["sample"] = 0
        elif a["event"] == SWITCH and a["task"] == SERVICE:
            assert (a["pages"], b["pages"]) in ((24, 31), (20, 21))
            b["pages"] = a["pages"]
        else:
            assert a["event"] == "initial task supervisor reply" and (a["handle"], a["operation"]) == (86, 88)
            assert (a["r3"], b["r3"]) == (2034048, 141828)
            b["r3"] = a["r3"]
        assert a == b


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 3)
    cases = [load_rows(PREFIX.with_name(f"iml-{case}.ndjson.gz")) for case in ("trial", "high")]
    for i, rows in enumerate(cases):
        check(rows, 255*i)
        if len(sys.argv) == 3:
            with Path(sys.argv[i+1]).open() as log:
                turns = [json.loads(line.split(" ", 1)[1]) for line in log if line.startswith("AFTER_SLEEP ")]
            assert len(turns) == 335 and all(t[0]["event"] == RESUME for t in turns)
            assert [r for turn in turns[:21] for r in turn] == load_rows(PREFIX)
            assert [r for turn in turns[21:] for r in turn] == rows
    compare(*cases)
    for event, key in ((COPIED, "src"), (SPLIT, "leaf"), (LED_COPY, "rx"), (DEADLINE, "deadline")):
        altered = deepcopy(cases[0])
        matching(altered, event)[0][key] ^= 1
        try:
            check(altered, 0)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    print("Checked both IML continuations, GPIO differences, fan deadline and four negative controls.")
