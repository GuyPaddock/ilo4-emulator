"""Compare scheduled HEALTH index publication and the original empty reload."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_reload_trace import EXPECTED as EMPTY
from check_thermal_workers_trace import load_rows, matching, ordered, single

EXPECTED = EMPTY.with_name("fan-volume.ndjson.gz")
CATALOG = "synthetic UEFI catalog read"
COPIED = "synthetic HEALTH record read"
SNAPSHOT = "HEALTH index snapshot"
STORE = "HEALTH index store"
NOTICE = "HEALTH locked event call"
MAPPING = "HEALTH index mapping"
TIMER = "runtime lookup timer armed"
HEALTH = 0x22A28000


def check_reads(rows: list[dict]) -> None:
    """Link both keyed lookups to the actual transfer and native reader sequence."""
    assert rows[:131] == load_rows(EMPTY)[-1][:131] and rows[131]["event"] == CATALOG
    sample = matching(rows, CATALOG)
    parts = [(0x800000, 64), (0x800040, 24), (0x800058, 28)]
    expected = [(2, 0, *part) for part in parts] + [(3, i, *part) for i in range(3) for part in parts[:2]]
    assert [(r["query"], r["scan"], r["address"], r["length"]) for r in sample] == expected
    misses = matching(rows, "modeled UEFI header read")
    assert [(r["query"], r["scan"], r["address"], r["length"]) for r in misses] == [
        (3, i, pos, 64) for i in range(3) for pos in range(0x810000, 0x1000000, 65536)]
    assert [r["result"] for r in matching(rows, "UEFI scan before sleep")] == [3] * 3
    _, primary, secondary = matching(rows, "HEALTH UEFI delivery", task=HEALTH, handle=88)
    _, transfer, retry = matching(rows, "UEFI response copied", length=152)
    found = single(rows, "UEFI catalog response", status=0, origin=0x800070, length=1008, physical=0x22928000)
    absent = single(rows, "UEFI lookup response", query=3, status=3, physical=found["physical"])
    received = single(rows, "HEALTH received UEFI data", query=2, status=0, resumed_prefix=0x18000000)
    failed = single(rows, "HEALTH received UEFI data", query=3, status=3, resumed_prefix=0x04000000)
    chunks = matching(rows, COPIED, task=HEALTH)
    assert [(r["address"], r["length"]) for r in chunks] == [
        (found["origin"] + i, min(64, 1008-i)) for i in range(0, 1008, 64)]
    first, second = matching(rows, "HEALTH index entry")
    ordered(rows, primary, *sample[:3], found, transfer, received, *chunks, first, secondary,
            *sample[3:], misses[-1], absent, retry, failed, second)


def check_publication(rows: list[dict]) -> None:
    """Verify each count and offset store, including both final decrements."""
    blank = single(rows, "HEALTH locked platform read", local=0x190F50, value=0, physical=0x2295C000)
    offsets = [0x2000, *range(0x2060, 0x23E0, 128)]
    stores = [(0x1782B9C, 0x1F50, 4, 0)]
    stores.extend((0x9CD08, 0x1F50, 2, i) for i in range(1, 8))
    stores.append((0x9CDFC, 0x1F50, 2, 0))
    for i, value in enumerate(offsets):
        if i:
            stores.append((0x9D05C, 0x1F50, 2, i))
        stores.append((0x9D068, 4*i, 4, value))
    stores.append((0x9D608, 0x1F50, 2, 6))
    snapshots = matching(rows, SNAPSHOT)
    assert len(snapshots) == 3 and len(matching(rows, STORE)) == 50
    for build, entry, snapshot in zip((1, 2), matching(rows, "HEALTH index entry"), snapshots[:2], strict=True):
        writes = matching(rows, STORE, build=build)
        assert entry["lr"] == snapshot["pc"] == (0x64864, 0x649F0)[build-1]
        assert [(r["pc"], r["offset"], r["width"], r["value"]) for r in writes] == stores
        ordered(rows, blank, entry, *writes, snapshot)
    maps = matching(rows, MAPPING)
    assert [r["local"] for r in maps] == [0x191000] + [0x18F000, 0x190000, 0x191000] * 2
    assert [r["prefix"] for r in maps] == [0x18000000] * 4 + [0x4000000] * 3
    assert all(r["physical"] == blank["physical"] + r["local"] - 0x190000 for r in maps)
    for r in snapshots:
        assert r["count"] == 6 and r["first"] == 1 and r["offsets"] == offsets
        assert r["locks"] == [85, 86, 87] and r["physical"] == blank["physical"]
    event = single(rows, NOTICE, code=127, lr=0x64A28, task=HEALTH)
    lookup = single(rows, "runtime resource lookup reply", name="iLOEvents", response_word=138, task=HEALTH)
    timer = single(rows, TIMER, task=HEALTH, handle=66, remaining_q32=5 << 32, board_counter=8777042)
    wait = rows[-2]
    assert wait["event"] == "native task switch" and wait["task"] == HEALTH and wait["state"] == 21
    assert wait["operation"] == 153 and wait["handle"] == 66 and wait["resume"] == snapshots[-1]["pc"]
    ordered(rows, snapshots[0], snapshots[1], event, lookup, timer, wait, snapshots[-1])
    assert not matching(rows, "HEALTH reload locks released") and not matching(rows, "HEALTH platform load return")


def check(rows: list[dict]) -> None:
    assert len(rows) == 1637
    check_reads(rows)
    check_publication(rows)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    trace = load_rows(EXPECTED)
    check(trace)
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            fresh, = (json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("FAN_VOLUME "))
        assert fresh == trace
    for event, key in ((CATALOG, "address"), (COPIED, "length"), (MAPPING, "physical"),
                       (STORE, "value"), (SNAPSHOT, "count"), (NOTICE, "code"), (TIMER, "remaining_q32")):
        changed = deepcopy(trace)
        matching(changed, event)[-1][key] ^= 1
        try:
            check(changed)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    print("Verified both native index builds, locked event 127, timer 66 and seven negative controls.")
