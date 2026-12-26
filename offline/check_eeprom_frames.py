"""Bind the suspended EEPROM poll to the scheduled messaging task and its callers."""

from ast import literal_eval
from copy import deepcopy
import json
from pathlib import Path
import sys

from check_eeprom_queue_trace import EXPECTED as QUEUE, POLL, TIMEOUT
from check_fan_retry_trace import ROM
from check_peci_start_trace import load_rows, matching, single

EXPECTED = QUEUE.with_name("eeprom-frames.ndjson")
TASKS = QUEUE.with_name("health-provider-tasks.ndjson.gz")

# Frame sizes in bytes, outermost first. Each BL is followed by the saved return.
CHAIN = (
    (0x136B0, 44, 0x17A3EE4),
    (0x17CE0, 116, 0x136C8),
    (0x178F8, 48, 0x17FD0),
    (0x1779C, 56, 0x179C8),
    (0x175B8, 36, 0x177CC),
)


def check_stack(frames: list, top: int, sp: int, entry: bool) -> None:
    """Validate frame layout independently of the absolute stack location."""
    cursor = top
    chain = CHAIN[:-1] if entry else CHAIN
    for (start, size, link), (fp, saved_sp, lr, saved_pc) in zip(chain, reversed(frames), strict=True):
        assert fp == cursor - 4 and saved_sp == cursor
        assert lr == link and saved_pc == start + 12
        cursor -= size
    assert cursor == sp


def dispatch(tasks: list[dict]) -> dict:
    """Require construction, activation and dispatch of the same child."""
    launch = single(tasks, "provider activation request", name="VascomMsgSvcIlo", handle=134, entry=0x136B0)
    created = single(tasks, "provider task operation completed", task=launch["task"], child=launch["child"],
                     handle=launch["handle"], operation=24, state=4)
    activated = single(tasks, "provider task operation completed", task=launch["task"], child=launch["child"],
                       handle=launch["handle"], operation=54, state=0)
    first = single(tasks, "provider child first instruction", task=launch["child"], pc=launch["entry"], sp=launch["sp"])
    assert tasks.index(created) < tasks.index(launch) < tasks.index(activated) < tasks.index(first)
    return launch


def read_log(path: Path, launch: dict) -> list[dict]:
    tasks, rows = [], []
    with path.open() as stream:
        for line in stream:
            if line.startswith(("PROVIDER_LIFECYCLE ", "PROVIDER_OBJECT ", "PROVIDER_ACTIVATE ")):
                tasks.append(literal_eval(line.split(" ", 1)[1]))
            elif line.startswith("EEPROM_FRAMES "):
                if not rows:
                    assert dispatch(tasks) == launch
                rows.append(json.loads(line.split(" ", 1)[1]))
    return rows


def check(rows: list[dict], launch: dict, polls: list[dict]) -> None:
    assert len(rows) == len(polls) == 8
    for row, poll in zip(rows, polls, strict=True):
        assert row["task"] == launch["child"] == poll["task"]
        assert (row["pc"], row["count"]) == (poll["pc"], poll["count"])
        assert launch["bottom"] <= row["sp"] < launch["sp"] <= launch["top"]
        check_stack(row["frames"], launch["sp"], row["sp"], row["pc"] == 0x175B8)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    launch = dispatch(load_rows(TASKS))
    polls = [r for source in (ROM, TIMEOUT, QUEUE) for r in matching(load_rows(source), POLL)]
    with EXPECTED.open() as stream:
        saved = [json.loads(line) for line in stream]
    rows = read_log(Path(sys.argv[1]), launch) if len(sys.argv) == 2 else saved
    check(rows, launch, polls)
    assert rows == saved
    for index in range(5):
        for field in range(4):
            altered = deepcopy(rows)
            # A consistently corrupted caller would still compare equal across retries.
            for row in altered[1:]:
                row["frames"][index][field] ^= 4
            try:
                check(altered, launch, polls)
            except AssertionError:
                continue
            raise AssertionError((index, field))
    print("Matched eight EEPROM stack snapshots and rejected 20 altered caller chains.")
