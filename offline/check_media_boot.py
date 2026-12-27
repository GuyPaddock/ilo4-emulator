"""Check both scheduled media branches after the zero PERSTAT trial."""

import sys

from check_peci_clients_trace import verify
from check_perstat import ZERO
from check_thermal_workers_trace import RESUME, SUPERVISOR, Rows, load_rows, matching, ordered, single

MEDIA = 0x227D6000
READ = "modeled media boot status"
BOARD = "modeled media board byte"
STEP = "media boot instruction"
PENDING = "media device read pending"
WAIT = "timer blocked into idle"


def check(rows: Rows, sample: int) -> None:
    turns = matching(rows, RESUME)
    assert [r["task"] for r in turns] == [0x2264B000, 0x2264B000, 0x240B1000, MEDIA]
    assert turns[-1]["partition"] == 7
    read = single(rows, READ, task=MEDIA, width=2, physical=0x80000074, local=0x1F00074,
                  pc=0x14E20, value=sample)
    steps = matching(rows, STEP)
    expected = ([0x14E2C, 0x14E54, 0x14E58, 0x2DC74, 0x2DCA8] if sample else
                [0x14E64, 0x14E68, 0x2EE78, 0x2EE7C, 0x14E6C, 0x14E70])
    assert [r["pc"] for r in steps] == [0x14E08, 0x14E24, *expected]
    assert all(r["task"] == MEDIA for r in steps)
    assert steps[1]["r0"] == sample and steps[1]["r1"] == read["local"]
    ordered(rows, *turns, steps[0], read, *steps[1:])
    if sample:
        assert not matching(rows, BOARD) and not matching(rows, WAIT, task=MEDIA)
        log = single(rows, SUPERVISOR, partition=7, operation=88, handle=113, status=0)
        end = single(rows, PENDING, pc=0x1BE30, local=0x1F10304, physical=0xC0000304, width=1, task=MEDIA)
        ordered(rows, steps[3], log, steps[4], steps[-1], end)
    else:
        assert not matching(rows, PENDING)
        assert (steps[4]["r0"], steps[4]["r1"], steps[4]["r2"]) == (120, 0x1F14035, 0xFF01)
        reply = single(rows, SUPERVISOR, partition=7, operation=79, handle=120, status=0, r3=0x1F14035)
        board = single(rows, BOARD, task=MEDIA, pc=0x2EEB0, physical=0xD1000035, width=1, value=0)
        assert steps[-1]["r0"] == 100
        assert matching(rows, WAIT)[0]["remaining_q32"] == 4294
        wait = single(rows, WAIT, task=MEDIA, handle=57, remaining_q32=429496729)
        end = single(rows, "idle clock delivery", task=MEDIA, handle=57, operation=153)
        assert wait["deadline"] > end["now"]
        ordered(rows, steps[4], reply, steps[5], board, steps[-1], wait, end)
    assert end is rows[-1]


if __name__ == "__main__":
    assert __debug__ and (len(sys.argv) == 1 or len(sys.argv) == 3 and sys.argv[2] in ("clear", "set"))
    paths = []
    for name, sample in (("clear", 0), ("set", 256)):
        log = sys.argv[1] if len(sys.argv) == 3 and name == sys.argv[2] else None
        controls = [(READ, "physical"), (READ, "value"), (READ, "width"), (STEP, "pc")]
        controls += [(PENDING, "physical")] if sample else [(BOARD, "value"), (WAIT, "remaining_q32")]
        path = ZERO.with_name(f"media-boot-{name}.ndjson.gz")
        verify(path, "MEDIA_BOOT", lambda rows: check(rows, sample), controls, log)
        paths.append(path)
    clear, asserted = map(load_rows, paths)
    index = clear.index(single(clear, READ))
    assert clear[:index] == asserted[:index]
