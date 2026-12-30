"""Compare HEALTH handoffs, activation and first execution with the archived replay."""

import json
from pathlib import Path
import sys

from check_smif_transfer_trace import EXPECTED as SMIF, LOOKUP, RESUME, SUPERVISOR, SWITCH, load_rows, matching, single

EXPECTED = SMIF.with_name("health-interface.ndjson.gz")
PREVIEW = SMIF.with_name("health-interface-preview.ndjson")
Rows = list[dict]


def verify_references(delivery: dict, source: dict, namespace: int) -> None:
    refs = delivery["transfers"]
    assert [r["kind"] for r in refs] == [6, 1, 2, 2]
    assert [r["source"] for r in refs] == [row[1] for row in source["rows"][1:5]]
    assert len({r["received"] for r in refs}) == len({r["reference"] for r in refs}) == 4
    assert len({r["target"] for r in refs}) == 4
    for ref in refs:
        assert ref["owner"] == namespace
        assert ref["slot"] != ref["reference"] != ref["target"]
        assert (ref["target"] == ref["slot"]) == (ref["kind"] != 1)


def read_log(path: Path) -> Rows:
    """Read the single interface report in a fresh cold replay.

    Args:
        path: Captured runner output.
    """
    with path.open() as stream:
        rows, = (json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("HEALTH_INTERFACE "))
    return rows


def check(rows: Rows, previous: Rows) -> None:
    preview = [json.loads(line) for line in PREVIEW.read_text().splitlines()]
    pending = previous[-1]
    assert pending == preview[1] and not preview[0]["qualified"]
    sources = [pending, preview[-1]]
    parent, handler = pending["task"], pending["handler"]
    delivered = matching(rows, "HEALTH handler delivery")
    assert len(delivered) == 2
    positions = {id(row): i for i, row in enumerate(rows)}

    def ordered(*events: dict) -> None:
        indexes = [positions[id(r)] for r in events]
        assert sorted(set(indexes)) == indexes

    initial = matching(preview, "preview reference transfer")
    for old, new in zip(initial, delivered[0]["transfers"], strict=True):
        assert all(new[k] == old[k] for k in new)
    first = single(preview, "preview handler delivery")
    assert first["sender"] == delivered[0]["tx"] and first["receiver"] == delivered[0]["rx"]
    assert first["send_cursor"] == delivered[0]["src"] + 96
    assert first["receive_cursor"] == delivered[0]["dst"] + 96
    activation = matching(rows, "HEALTH child activated")
    assert len(activation) == 2
    second = single(rows, "HEALTH next child prepared")
    assert second["state"] == 4 and second["child"] == sources[1]["child"]
    assert delivered[0]["frames"] == pending["frames"]
    assert delivered[0]["transfers"][1]["target"] == delivered[1]["transfers"][1]["target"]
    assert len({ref["reference"] for d in delivered for ref in d["transfers"]}) == 8
    ordered(delivered[0], activation[0], second, delivered[1], activation[1])
    frames = set()
    for source, delivery, active in zip(sources, delivered, activation, strict=True):
        task = source["child"]
        assert delivery["child"] == task and delivery["parent"] == parent and delivery["handler"] == handler
        assert source["state"] == 4 and active["state"] == 0 and active["priority"] == 127
        verify_references(delivery, source, initial[0]["owner"])
        assert delivery["handle"] == source["rows"][1][1]
        assert len(set(delivery["frames"])) == 2 and not frames.intersection(delivery["frames"])
        frames.update(delivery["frames"])
        reply = single(rows, "HEALTH handler reply", child=task)
        assert (delivery["tx"], delivery["rx"]) == (reply["tx"], reply["rx"])
        assert reply["fields"] == [128, 0, int.from_bytes(b"FREE", "little"), 0]
        send = rows[positions[id(delivery)] - 1]
        assert (send["event"], send["task"], send["next_task"]) == (SWITCH, parent, handler)
        assert (send["handle"], send["operation"], send["state"]) == (46, 152, 21)
        status = rows[positions[id(reply)] + 1]
        assert (status["event"], status["handle"], status["operation"], status["status"]) == (SUPERVISOR, 53, 66, 0)
        assert status["r3"] == delivery["transfers"][0]["received"]
        assert single(rows, SUPERVISOR, partition=8, handle=delivery["handle"], operation=54)["status"] == 0
        started = single(rows, "HEALTH child entered", child=task)
        frame = single(rows, "HEALTH child stack frame", child=task)
        call = single(rows, "HEALTH child first call", child=task)
        for event in (delivery, active, started, frame, call):
            assert all(source[k] == event[k] for k in ("child", "entry", "stack", "name"))
            assert event["frames"] == delivery["frames"] and event["handle"] == delivery["handle"]
        switch = single(rows, SWITCH, next_task=task, pc=source["entry"])
        resume = single(rows, RESUME, task=task, entry=source["entry"])
        assert switch["sp"] == started["sp"] and started["pc"] == source["entry"]
        assert frame["pc"] == started["pc"] + 16 and frame["sp"] == call["sp"]
        assert source["stack"][0] <= frame["sp"] < started["sp"] <= source["stack"][1]
        if source["name"] == "eh_intf_servicer":
            assert (call["pc"], call["lr"], started["sp"] - frame["sp"]) == (0xAFFFC, 0x2A4A0, 40)
            assert call["r1"] == call["sp"] + 12
        else:
            assert source["name"] == "eh_intf_daemon"
            assert (call["pc"], call["lr"], started["sp"] - frame["sp"]) == (0x17A52F4, 0x2A594, 104)
            assert call["r0"] == 1
        ordered(delivery, reply, active, switch, resume, started, frame, call)
    assert len({r["digest"] for r in matching(rows, "HEALTH child entered")}) == 1
    servicer, daemon = [entry["child"] for entry in sources]
    sem = single(rows, "native semaphore wait on unowned object", task=servicer)
    assert sem["handle"] == 103 and sem["selected"] == parent
    single(previous, SUPERVISOR, partition=8, handle=1, operation=85, r3=sem["handle"], status=0)
    timer = single(rows, "native peer timer wait", task=daemon)
    allocated = single(rows, SUPERVISOR, partition=8, handle=6, operation=67, r3=timer["handle"], status=0)
    armed = single(rows, SUPERVISOR, partition=8, handle=timer["handle"], operation=70, status=0)
    assert timer["remaining_q32"] == 1 << 32
    for wait in (sem, timer):
        switch = single(rows, SWITCH, task=wait["task"], handle=wait["handle"], operation=153)
        assert switch["state"] == 21 and switch["next_task"] == parent
        ordered(single(rows, "HEALTH child first call", child=wait["task"]), switch, wait)
    lookup = single(rows, LOOKUP, name="GpioService", task=parent)
    result = single(rows, "HEALTH GPIO lookup result", task=parent)
    final = rows[-1]
    assert lookup["response_word"] == result["result"] == 0 and lookup["handle"] == final["handle"]
    assert final["event"] == "HEALTH GPIO request queued" and final["task"] == parent
    assert final["payload"] == "e10301000000000000000000" and final["capacity"] == 515
    assert final["descriptor"] + 48 <= final["output"] <= final["input"] - final["capacity"]
    members = final["members"]
    assert [(m["partition"], m["priority"]) for m in members] == [(20, 190), (49, 127), (8, 127), (25, 1)]
    assert len({m["request"] for m in members}) == 4 and members[0]["request"] == final["head"]
    assert members[2]["task"] == parent and members[2]["request"] == final["request"]
    queued = single(rows, SWITCH, task=parent, handle=lookup["handle"], operation=152, state=21)
    ordered(delivered[1], sem, activation[1], lookup, allocated, armed, timer, result, queued, final)

def controls(rows: Rows, previous: Rows) -> int:
    cases = (
        ("HEALTH handler delivery", "handler", 0), ("HEALTH handler delivery", "frames", [0, 0]),
        ("HEALTH handler reply", "tx", 0), ("HEALTH child activated", "state", 4),
        ("HEALTH child activated", "priority", 190), ("HEALTH child entered", "pc", 0),
        ("HEALTH child stack frame", "sp", 0), ("HEALTH child first call", "lr", 0),
        ("HEALTH child first call", "r0", 0),
        ("HEALTH handler reply", "fields", [128, 0, 1024, 0]),
        ("HEALTH next child prepared", "state", 0),
        ("native semaphore wait on unowned object", "handle", 0),
        ("native peer timer wait", "remaining_q32", 0),
        ("HEALTH GPIO request queued", "head", 0),
        ("HEALTH GPIO request queued", "capacity", 512),
        ("HEALTH GPIO request queued", "payload", ""),
    )

    def reject(changed: Rows) -> None:
        try:
            check(changed, previous)
        except AssertionError:
            return
        raise AssertionError("altered interface sequence accepted")

    for label, key, value in cases:
        index = max(i for i, row in enumerate(rows) if row["event"] == label)
        assert rows[index][key] != value
        changed = rows.copy()
        changed[index] = dict(rows[index], **{key: value})
        reject(changed)
    last = max(i for i, row in enumerate(rows) if row["event"] == "HEALTH handler delivery")
    for field in ("target", "owner", "received"):
        refs = rows[last]["transfers"].copy()
        refs[1] = dict(refs[1], **{field: refs[1]["slot"] if field == "target" else refs[0]["received"]})
        changed = rows.copy()
        changed[last] = dict(rows[last], transfers=refs)
        reject(changed)
    a, b = [i for i, row in enumerate(rows) if row["event"] == "HEALTH child activated"]
    changed = rows.copy()
    changed[a], changed[b] = changed[b], changed[a]
    reject(changed)
    return len(cases) + 4


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    archive = load_rows(EXPECTED)
    actual = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else archive
    previous = load_rows(SMIF)
    check(actual, previous)
    count = controls(actual, previous)
    assert actual == archive
    print(f"Verified {len(actual)} HEALTH interface events and {count} negative controls.")
