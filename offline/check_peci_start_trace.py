"""Check monitor dispatch, PECI register access and feeder activation."""

from copy import deepcopy
import json
from pathlib import Path
import sys

from check_gpio_scan_trace import (
    ACTIVATED, DELIVERY, EXPECTED as SCAN, PREPARED, RESUME, Rows, SUPERVISOR,
    SWITCH, load_rows, matching, single,
)

EXPECTED = SCAN.with_name("peci-start.ndjson.gz")
LOOKUP = "runtime resource lookup reply"
ENTER = "HEALTH child entered"
FRAME = "HEALTH child stack frame"
CALL = "HEALTH child first call"
BOARD = "PECI board sample"
STORE = "PECI simulated store"
READ = "PECI modeled readback"
RETURN = "PECI ROM lookup returned"
READY = "PECI feeder ready"
IDENTITY = ("child", "name", "entry", "handle", "frames", "stack")


def check(rows: Rows, monitor: dict) -> None:
    parent, child = monitor["parent"], monitor["child"]
    positions = {id(row): i for i, row in enumerate(rows)}
    frames, switches = matching(rows, RESUME), matching(rows, SWITCH)
    prepared = single(rows, PREPARED)
    assert [r["task"] for r in frames] == [parent, child, parent, prepared["handler"], child, parent]
    for before, switch, after in zip(frames[:-1], switches, frames[1:], strict=True):
        assert positions[id(before)] < positions[id(switch)] < positions[id(after)]
        assert before["task"] == switch["task"]
        assert (switch["next_task"], switch["pc"]) == (after["task"], after["entry"])

    driver = single(rows, LOOKUP, name="IODPECI", task=parent, handle=165, response_word=0)
    assert (driver["driver"], driver["owner"], driver["cursor"]) == (0x200F3728, 0x221BD000, 1404808)
    entered, frame, call = (single(rows, label) for label in (ENTER, FRAME, CALL))
    for key in IDENTITY:
        assert monitor[key] == entered[key] == frame[key] == call[key]
    assert entered["pc"] == frames[1]["entry"] == monitor["entry"] == 0x2E4DC
    assert entered["sp"] == switches[0]["sp"] == monitor["stack"][1] & ~7
    assert frame["pc"] == entered["pc"] + 12 and frame["sp"] == call["sp"] == entered["sp"] - 20
    assert (call["pc"], call["lr"]) == (0x866A8, 0x2E4F8)
    rom = single(rows, LOOKUP, name="romchf_service", task=child, response_word=0, handle=166)
    result = single(rows, RETURN, task=child, pc=0x18818BC, name=0x864C8, result=0)
    queue = single(rows, LOOKUP, name="BB_VCOM_MSG_Q", task=child, response_word=138)

    board = single(rows, BOARD, task=parent, pc=0x2E6E0, physical=0xC00000A0, value=0)
    first, second = matching(rows, STORE)
    read = single(rows, READ)
    for event, pc, address, value in (
        (first, 0x2E6F8, 0x80000408, 0x3D090010),
        (second, 0x2E704, 0x8000040C, 0x80),
        (read, 0x2E8F4, 0x80000408, first["value"]),
    ):
        assert (event["task"], event["pc"], event["physical"], event["width"], event["value"]) == (
            parent, pc, address, 4, value)

    delivery, reply, active, ready = (single(rows, label) for label in (
        DELIVERY, "HEALTH handler reply", ACTIVATED, READY))
    assert prepared["parent"] == delivery["parent"] == ready["parent"] == parent
    assert prepared["handler"] == delivery["handler"] and prepared["state"] == 4
    for key in IDENTITY:
        assert prepared[key] == delivery[key] == active[key] == ready[key]
    assert ready["name"] == "PECI bb feeder" and ready["handle"] == 171 and ready["entry"] == 0x2F3D0
    assert ready["stack"] == [45056, 48836] and len(ready["frames"]) == 1
    refs = delivery["transfers"]
    assert [r["kind"] for r in refs] == [6, 1, 2, 2] and refs[0]["source"] == ready["handle"]
    assert len({r["owner"] for r in refs}) == 1 and len({r["reference"] for r in refs}) == 4
    assert (delivery["tx"], delivery["rx"]) == (reply["tx"], reply["rx"])
    assert reply["fields"] == [128, 0, int.from_bytes(b"FREE", "little"), 0]
    assert reply["child"] == ready["child"] and ready["child"] not in {r["task"] for r in frames}
    assert active["state"] == 0 and active["priority"] == 127 and rows[-1] is ready
    activation = single(rows, SUPERVISOR, operation=54, handle=171, status=0, partition=8)
    order = [frames[0], driver, frames[1], entered, frame, call, rom, frames[2], board, first,
             second, read, prepared, delivery, frames[3], reply, frames[4], result, queue,
             frames[5], active, activation, ready]
    indices = [positions[id(r)] for r in order]
    assert indices == sorted(indices)


def controls(rows: Rows, monitor: dict) -> int:
    changes = [(SWITCH, "pc"), (SWITCH, "next_task"), (LOOKUP, "driver"), (LOOKUP, "owner"),
               (LOOKUP, "cursor"), (ENTER, "handle"), (FRAME, "sp"), (CALL, "lr"), (BOARD, "value"),
               (STORE, "physical"), (STORE, "value"), (READ, "value"), (RETURN, "result"),
               (PREPARED, "state"), (DELIVERY, "tx"), (ACTIVATED, "priority"), (READY, "child")]
    for event, key in changes:
        altered = deepcopy(rows)
        matching(altered, event)[0][key] ^= 1
        try:
            check(altered, monitor)
        except AssertionError:
            continue
        raise AssertionError((event, key))
    return len(changes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    monitor = load_rows(SCAN)[-1]
    actual = expected = load_rows(EXPECTED)
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            actual, = [json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("PECI_START ")]
    check(actual, monitor)
    count = controls(actual, monitor)
    assert actual == expected
    print(f"Matched {len(actual)} events through PECI feeder activation and {count} negative controls.")
