"""Check the HEALTH service publications following the fan sleep checkpoint."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_fan_power_trial import FAN, LAUNCH, PARENT, RESUME, SWITCH
from check_thermal_workers_trace import load_rows, matching, ordered, single

EXPECTED = LAUNCH.with_name("health-queue-trial.ndjson.gz")
LINK = "service directory endpoint"
CLEAR = "service queue cleared"
LEAF = "HEALTH new reference leaf"
ACTIVATE = "HEALTH child activated"
SERVICES = (
    ("HEALTH", 0x229DB000, 538, 243),
    ("PECI", 0x229D6000, 578, 245),
    ("platDefService", 0x229CF000, 605, 247),
    ("platDefChifService", 0x229CA000, 627, 248),
)
QUEUES = (
    (534, 257, 0xF000, 1, 2048, 16, 520),
    (574, 258, 0xBF000, 4, 512, 28, 523),
    (600, 601, 0x1FA000, 16, 128, 76, 535),
)


def check(rows: list[dict]) -> None:
    assert len(rows) == 452 and len(matching(rows, RESUME)) == 21
    assert all(FAN not in (r.get("task"), r.get("next_task")) for r in rows)
    assert len(matching(rows, CLEAR)) == 3
    links = matching(rows, LINK)
    assert len({r[k] for r in links for k in ("endpoint", "server")}) == 8
    for i, ((name, task, handle, slot), link) in enumerate(zip(SERVICES, links, strict=True)):
        assert (link["name"], link["task"], link["handle"], link["slot"]) == (name, task, handle, slot)
        wait = single(rows, SWITCH, task=task, operation=56, state=21, priority=133, next_task=PARENT)
        ordered(rows, link, wait)
        if i == 3:
            assert rows[-1] is wait
            continue
        source, view, page, count, width, offset, stores = QUEUES[i]
        constructor = single(rows, "service constructor", task=task, name=name)
        binding = single(rows, "service queue view", task=task, source=source, handle=view)
        region = single(rows, "private RAM region mapped", owner=binding["namespace"],
                        destination=binding["target"], page=0x12000000 + page)
        bounds = single(rows, "service queue bounds", task=task, args=[page, 4096, count, width])
        first = single(rows, "first region store", address=region["page"] + offset, size=4)
        clear = single(rows, CLEAR, task=task, stores=stores, physical=region["physical"],
                       owner=region["owner"], start=page + offset, end=page + offset + 4 * stores)
        submit = single(rows, "service queue registration submitted", task=task, source=source, name=name + "_queue")
        reply = single(rows, "service queue registration reply", task=task, name=submit["name"], response_word=0)
        ordered(rows, constructor, binding, region, bounds, first, clear, submit, reply, link)

    leaf = single(rows, LEAF, index=8)
    for name, handle, base in (("peci_service", 539, 548), ("peci_vc_mon", 557, 566),
                               ("platDefService", 579, 590), ("platDefChifSvc", 606, 619)):
        parent = 0x229D6000 if handle == 557 else PARENT
        delivery = single(rows, "HEALTH handler delivery", name=name, parent=parent, handle=handle)
        assert [r["received"] for r in delivery["transfers"]] == list(range(base, base + 4))
        if handle == 557:
            assert [r["reference"] for r in delivery["transfers"]] == [leaf["leaf"] + 64*i for i in range(4)]
            ordered(rows, leaf, delivery)
        child = delivery["child"]
        reply = single(rows, "HEALTH handler reply", child=child)
        active = single(rows, ACTIVATE, child=child, state=0, priority=127 if handle == 557 else 133)
        entry = single(rows, "HEALTH child entered", child=child, pc=delivery["entry"])
        call = single(rows, "HEALTH child first call", child=child)
        ordered(rows, delivery, reply, active, entry, call)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    recorded = load_rows(EXPECTED)
    check(recorded)
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            turns = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("AFTER_SLEEP ")]
        assert len(turns) == 21 and all(turn and turn[0]["event"] == RESUME for turn in turns)
        assert [row for turn in turns for row in turn] == recorded
    for event, key in ((LINK, "handle"), (CLEAR, "stores"), (LEAF, "leaf"), (ACTIVATE, "priority")):
        altered = deepcopy(recorded)
        matching(altered, event)[-1][key] ^= 1
        try:
            check(altered)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    print("Checked three queue clears, four directory endpoints, four child starts and four negative controls.")
