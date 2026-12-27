"""Check the three svcsILO waits and the scheduled autodet suspension."""

import sys

from check_peci_clients_trace import verify
from check_provider_config import CLIENT, EXPECTED as CONFIG, PARENT
from check_thermal_workers_trace import Rows, matching, ordered, single

EXPECTED = CONFIG.with_name("board-wait.ndjson.gz")
CHILD = "svcsILO child slot selected"
CALL = "provider activation request"
WAIT = "native semaphore wait on unowned object"
READ = "modeled request word"
WRITE = "discarded request word store"
DEVICE = "request device wait"
FILE = "partition 26 filesystem request"
POST = "parent timer posted"
STOP = "autodet suspended"
CLOCK = "idle clock delivery"


def check(rows: Rows) -> None:
    sequence = [
        single(rows, "exploratory svcsILO board read", task=PARENT, physical=0xC0000002, value=0),
        single(rows, "exploratory svcsILO board write", task=PARENT, physical=0xC0000002, value=16),
        single(rows, "modeled svcsILO platform byte read", task=PARENT, physical=0xD1000010, value=0),
        single(rows, "modeled svcsILO platform byte write", task=PARENT, physical=0xD1000010, value=8),
    ]
    for slot, child, name, semaphore in (
        (343, 0x2407A000, "Reset-VFS sync", 341),
        (348, 0x24078000, "RESET ILO", 339),
        (353, 0x24076000, "rstreq", None),
    ):
        call = single(rows, CALL, task=PARENT, handle=slot, child=child, name=name, priority=190, state=4)
        sequence.extend([call, single(rows, CHILD, parent=PARENT, child=child, handle=slot,
                                      priority=190, entry=call["entry"])])
        sequence.append(single(rows, "native task switch", task=PARENT, operation=54, handle=slot,
                               state=0, next_task=child, pc=call["entry"], sp=call["sp"]))
        if semaphore:
            sequence.append(single(rows, WAIT, task=child, handle=semaphore, selected=PARENT))
    files = matching(rows, FILE)
    assert [r["command"] for r in files] == [8, 18, 8, 13, 13, 13, 13, 4, 9]
    assert all(r["task"] == CLIENT for r in files)
    path = "i:/vol0/cfg/linkdet.bin"
    assert [r["path"] for r in files] == [path, "i:/vol0/cfg", path] + [""] * 6
    posted = single(rows, POST, record=0x240BB1C0, target=0x23FBBEC0)
    idle = single(rows, CLOCK, task=CLIENT, operation=98, handle=112)
    assert idle is rows[-1] and idle["now"] == idle["deadline"] + 1
    assert posted["deadline"] - (120 << 32) == idle["deadline"] - 4294
    ordered(rows, *sequence,
            single(rows, READ, task=0x24076000, physical=0xC00000B4, value=0, size=4),
            single(rows, WRITE, task=0x24076000, physical=0xC00000B4, value=1 << 15, size=4),
            single(rows, "native task switch", task=0x24076000, operation=153, handle=358, state=21,
                   priority=190, next_task=PARENT),
            single(rows, DEVICE, task=0x24076000, selected=PARENT, driver=0x200F0CB8),
            single(rows, "native svcsILO semaphore acquire", task=PARENT, handle=171, depth=0, owner=0),
            single(rows, CALL, task=PARENT, handle=361, name="OEM_service", priority=127),
            files[0], posted, *files[1:], single(rows, STOP, task=CLIENT, state=5, handle=112), idle)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [("native task switch", "sp"), (CALL, "priority"), (CHILD, "entry"), (WAIT, "handle"), (READ, "value"),
                (WRITE, "value"), (DEVICE, "driver"), (FILE, "command"), (POST, "deadline"),
                (STOP, "state"), (CLOCK, "operation")]
    verify(EXPECTED, "BOARD_WAIT", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
