"""Link the two device responses to the read boundary and the native timer record."""

import sys

from check_media_boot import MEDIA, PENDING, WAIT
from check_media_resume import BASE, CLOCK, SUPERVISOR
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, single

SAMPLE = "synthetic media sample"
STORE = "discarded media byte store"
COUNTER = "media board clock word"
NEXT = "next media byte pending"
CLEAR = BASE.with_name("media-poll-clear.ndjson.gz")
WAITING = BASE.with_name("media-poll-wait.ndjson.gz")


def check(rows: Rows, poll: int) -> None:
    prior = load_rows(BASE)
    pending = single(prior, PENDING, task=MEDIA, physical=0xC0000304, width=1)
    assert pending is prior[-1]
    clock = matching(prior, CLOCK)[-1]
    for row, (event, pc, value) in zip(rows[:3], [(SAMPLE, pending["pc"], 4), (STORE, 0x1BE40, 0),
                                                (SAMPLE, 0x1B9A4, poll)], strict=True):
        assert row == dict(event=event, task=MEDIA, pc=pc, physical=pending["physical"], width=1, value=value)
    if poll == 0:
        low, high, stop = rows[3:]
        assert low == dict(event=COUNTER, task=MEDIA, pc=0x4EE68, physical=0xC0000098,
                           width=4, value=clock["counter"])
        assert high == dict(low, pc=0x4EE6C, physical=0xC000009C, value=0)
        assert stop == dict(pending, event=NEXT, pc=0x1B92C)
    else:
        reply, wait, delivery = rows[3:]
        previous = single(load_rows(BASE.with_name("media-boot-clear.ndjson.gz")), WAIT, task=MEDIA, handle=57)
        assert (reply["event"], reply["partition"], reply["operation"], reply["handle"], reply["status"]) == (
            SUPERVISOR, 7, 70, previous["handle"], 0)
        assert wait == dict(previous, deadline=clock["now"] + previous["remaining_q32"])
        assert delivery["event"] == CLOCK and delivery["task"] == MEDIA and delivery["handle"] == 57
        assert delivery["counter"] == clock["counter"] + 1
        assert clock["now"] < delivery["now"] < wait["deadline"]


if __name__ == "__main__":
    assert __debug__ and (len(sys.argv) == 1 or len(sys.argv) == 3 and sys.argv[2] in ("clear", "wait"))
    for path, mode, value in [(CLEAR, "clear", 0), (WAITING, "wait", 2)]:
        log = sys.argv[1] if len(sys.argv) == 3 and sys.argv[2] == mode else None
        controls = [(SAMPLE, "pc"), (SAMPLE, "width"), (STORE, "value"), (STORE, "physical")]
        controls += ([(WAIT, "record"), (WAIT, "deadline"), (CLOCK, "counter")] if value else
                     [(COUNTER, "value"), (COUNTER, "physical"), (NEXT, "pc")])
        verify(path, "MEDIA_POLL", lambda rows: check(rows, value), controls, log)
