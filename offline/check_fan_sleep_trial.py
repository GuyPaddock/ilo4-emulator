"""Verify child activation and entry while the fan's two-second wait is outstanding."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_fan_power_trial import CLOCK, FAN, LAUNCH, PARENT, REGISTRATION, RESUME, SWITCH
from check_thermal_workers_trace import load_rows, matching, ordered, single

CHILDREN = (
    # Name, handle, entry, stack pages, first transferred reference, frame bytes, first call.
    ("knc", 416, 0x32F70, 1, 425, 52, 0x9B1D0),
    ("health", 432, 0x10FE4, 4, 447, 68, 0x9B198),
    ("health_power", 456, 0x14C38, 2, 467, 52, 0x7E934),
    ("health_power_on", 474, 0x14BB8, 2, 485, 20, 0x7E490),
    ("health_service", 495, 0x29214, 3, 508, 28, 0x17A5C90),
    ("health_vc_mon", 517, 0x28A60, 1, 526, None, None),
)
ACTIVATED = "HEALTH child activated"
FRAME = "HEALTH child stack frame"
DELIVERY = "HEALTH handler delivery"


def check(rows):
    assert len(rows) == 1030 and len(matching(rows, RESUME)) == 25
    assert not matching(rows, CLOCK) and not matching(rows, "modeled runnable clock sample")
    assert all(FAN not in (r.get("task"), r.get("next_task"), r.get("selected")) for r in rows)
    assert [r["name"] for r in matching(rows, ACTIVATED)] == [c[0] for c in CHILDREN]
    growth = matching(rows, "HEALTH handler references appended")
    for (name, handle, entry, pages, first, size, target), added in zip(CHILDREN, growth, strict=True):
        creator = 0x229DB000 if name == "health_vc_mon" else PARENT
        prepared = single(rows, "HEALTH next child prepared", name=name, parent=creator, state=4)
        child = prepared["child"]
        posted = single(rows, DELIVERY, child=child, name=name, parent=creator, handler=0x22A22000)
        reply = single(rows, "HEALTH handler reply", child=child, tx=posted["tx"], rx=posted["rx"])
        assert reply["fields"][:2] == [128, 0]
        active = single(rows, ACTIVATED, child=child, handle=handle, name=name, entry=entry, state=0)
        assert active["priority"] == (133 if name == "health_service" else 127)
        for key in ("stack", "frames", "entry", "handle"):
            assert active[key] == prepared[key] == posted[key]
        lo, top = active["stack"]
        assert lo % 4096 == 0 and (pages - 1) * 4096 < top - lo <= pages * 4096
        assert len(set(active["frames"])) == pages
        assert added["handles"] == list(range(first, first + 4))
        assert [t["received"] for t in posted["transfers"]] == added["handles"]
        assert [t["kind"] for t in posted["transfers"]] == [6, 1, 2, 2]
        assert posted["transfers"][0]["source"] == handle
        ordered(rows, prepared, added, posted, reply, active)
        if target is None:
            assert rows[-1] == single(rows, "HEALTH thermal child ready", parent=creator, child=child)
            assert not matching(rows, "HEALTH child entered", child=child)
            continue
        entered = single(rows, "HEALTH child entered", child=child, pc=entry)
        frame = single(rows, FRAME, child=child)
        call = single(rows, "HEALTH child first call", child=child, pc=target)
        assert entered["sp"] == top & ~7
        assert lo <= call["sp"] == frame["sp"] == entered["sp"] - size
        ordered(rows, active, entered, frame, call)
        if name == "health_service":
            switch = single(rows, SWITCH, task=PARENT, operation=54, handle=handle, next_task=child, pc=entry)
            assert switch["sp"] == entered["sp"] and (call["r0"], call["r1"]) == (127, 0x28A60)
            ordered(rows, active, switch, entered, call, single(rows, DELIVERY, parent=child))
    single(rows, "shared selector read", task=0x229EC000, pc=0x834B4, physical=0x80200070)
    single(rows, "runtime resource lookup reply", task=0x229E6000, name="debug_fyi", response_word=138)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    rows = load_rows(LAUNCH.with_name("fan-sleep-trial.ndjson.gz"))
    check(rows)
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as log:
            turns = [json.loads(line[15:]) for line in log if line.startswith("POWER_API_TURN ")]
        assert len(turns) == 172
        for segment, archive in ((turns[:48], LAUNCH), (turns[48:92], REGISTRATION),
                                 (turns[92:147], LAUNCH.with_name("fan-power-trial.ndjson.gz"))):
            assert [r for turn in segment for r in turn] == load_rows(archive)
        assert [r for turn in turns[147:] for r in turn] == rows
    for event, key in ((ACTIVATED, "priority"), (DELIVERY, "entry"), (FRAME, "sp"), (SWITCH, "next_task")):
        altered = deepcopy(rows)
        if event == SWITCH:
            single(altered, event, task=PARENT, operation=54, handle=495)[key] ^= 1
        else:
            matching(altered, event)[-1][key] ^= 1
        try:
            check(altered)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    print("Checked six activations, five child entries, nested creation and four negative controls.")
