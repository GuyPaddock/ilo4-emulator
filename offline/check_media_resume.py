"""Validate the scheduled USB diagnostic return and embedded-media wakeup."""

import sys

from check_dvi_services import CLOCK, EXPECTED as DVI
from check_fan_deadline import PATH, pending_wait, rearmed_wait
from check_fan_rearm import EXPECTED as REARM
from check_media_boot import MEDIA, PENDING, STEP, WAIT
from check_peci_clients_trace import RESUME, SWITCH, verify
from check_service_post import EXPECTED as POST
from check_task_monitor import EXPECTED as PRIOR
from check_thermal_workers_trace import SUPERVISOR, Rows, load_rows, matching, ordered, single

TASK = 0x240A9000
BUSY = 0x2264B000
READ = "modeled svcsILO diagnostic read"
RETURN = "svcsILO USB diagnostic returned"
BASE = PRIOR.with_name("media-resume.ndjson.gz")
ALT = PRIOR.with_name("media-resume-alt.ndjson.gz")


def check(rows: Rows, samples: tuple[int, int], prior: Rows, pending: dict, timer: dict) -> None:
    turns = matching(rows, RESUME)
    assert [r["task"] for r in turns] == [TASK, BUSY, BUSY, BUSY, MEDIA]
    assert turns[0]["task"] == prior[-2]["next_task"] and turns[0]["entry"] == prior[-2]["pc"]
    assert turns[0]["partition"] == 25 and turns[-1]["partition"] == 7
    reads = matching(rows, READ)
    expected = [(0x19524, 0x1F13000, 0xC0010000, samples[0]),
                (0x1952C, 0x1F13014, 0xC0010014, samples[1]),
                (0x45874, 0x1F02070, 0x80200070, 0)]
    for row, (pc, local, physical, value) in zip(reads, expected, strict=True):
        assert (row["task"], row["pc"], row["local"], row["physical"]) == (TASK, pc, local, physical)
        assert row["descriptor"] == (physical & ~4095) | 0xFF2
        assert row["size"] == 4 and row["value"] == value
    replies = matching(rows, SUPERVISOR, partition=25)
    assert [(r["handle"], r["operation"], r["status"]) for r in replies] == [
        (119, 153, 0), (118, 153, 0), (118, 88, 0), (119, 88, 0), (296, 70, 0)]
    result = single(rows, RETURN, task=TASK, caller=0x195F8, before=[0x8000, 0x8100], after=[0x8000, 0x8140])
    assert result["stores"] == [[0x19944, 0x5C0B8, 4, 0x8000], [0x19944, 0x5C0BC, 4, 0x8140]]
    wait = single(rows, WAIT, task=TASK, handle=296, remaining_q32=429496729)
    clocks = matching(rows, CLOCK)
    assert [r["task"] for r in clocks] == [TASK, BUSY, BUSY]
    assert wait["deadline"] - wait["remaining_q32"] == matching(prior, CLOCK)[-1]["now"]
    assert clocks[0]["now"] < clocks[1]["now"] < timer["deadline"] <= clocks[2]["now"]
    assert clocks[2]["now"] - timer["deadline"] == 150325
    switch = single(rows, SWITCH, task=BUSY, next_task=MEDIA, handle=55, operation=153)
    assert switch["pc"] == timer["resume"] == turns[-1]["entry"]
    steps = matching(rows, STEP, task=MEDIA)
    assert [r["pc"] for r in steps] == [0x14E74, 0x14E98, 0x14E9C]
    assert steps[0]["r0"] == 0 and steps[-1]["r0"] == 0
    assert pending == rows[-1]
    ordered(rows, turns[0], *replies[:3], *reads, replies[3], result, replies[4], wait,
            clocks[0], turns[1], clocks[1], turns[2], clocks[2], turns[3], switch, turns[4], *steps, rows[-1])


if __name__ == "__main__":
    assert __debug__ and (len(sys.argv) == 1 or len(sys.argv) == 3 and sys.argv[2] in ("zero", "alt"))
    prior = load_rows(PRIOR)
    timer = single(load_rows(PRIOR.with_name("media-boot-clear.ndjson.gz")), WAIT, task=MEDIA, handle=57)
    # Rule out an earlier dispatch of the media worker between the two recordings.
    for name in PATH[PATH.index("media-boot-clear") + 1:] + ("fan-rearm", "dvi-services", "service-post", "task-monitor"):
        intervening = load_rows(PRIOR.with_name(name + ".ndjson.gz"))
        assert all(MEDIA not in (r.get("task"), r.get("next_task"), r.get("selected")) for r in intervening)
        assert all(r["now"] < timer["deadline"] for r in matching(intervening, CLOCK))
    pending = single(load_rows(PRIOR.with_name("media-boot-set.ndjson.gz")), PENDING, task=MEDIA,
                     physical=0xC0000304, local=0x1F10304, pc=0x1BE30, width=1)
    controls = [(READ, key) for key in ("pc", "physical", "descriptor", "local", "size", "value")]
    controls += [(RETURN, "caller"), (WAIT, "remaining_q32"), (CLOCK, "task"), (SWITCH, "pc"),
                 (STEP, "pc"), (PENDING, "physical")]
    for path, name, samples in [(BASE, "zero", (0, 0)), (ALT, "alt", (1, 1 << 31))]:
        log = sys.argv[1] if len(sys.argv) == 3 and sys.argv[2] == name else None
        verify(path, "MEDIA_RESUME", lambda rows: check(rows, samples, prior, pending, timer), controls, log)
    baseline, alternate = load_rows(BASE), load_rows(ALT)
    for read in matching(alternate, READ)[:2]:
        read["value"] = 0
    assert baseline == alternate
    arm, earlier = pending_wait()
    _, gap = rearmed_wait(arm, earlier, load_rows(REARM) + load_rows(DVI) + load_rows(POST) + prior + baseline)
    assert gap == 283424891
