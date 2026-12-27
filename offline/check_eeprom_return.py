"""Follow the last scheduled acknowledgement attempt through its caller return."""

import sys

from check_eeprom_cycles import FRAME, LOOKUP, POLL, PRIOR, RETRYING, check_attempt
from check_eeprom_frames import TASKS, check_stack, dispatch
from check_ers_wait import EXPECTED as PREVIOUS, OCCUPIED
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single
from check_worker_delays_trace import check_callback

EXPECTED = PREVIOUS.with_name("eeprom-return.ndjson.gz")
REQUEST = "partition 10 filesystem request"
HEADER = "partition 10 filesystem header and path delivered"
REPLY = "PJFS client reply completed"
LOG = "I2C BLACKBOX delivery"
LOG_REPLY = "resumed client BLACKBOX reply"
RETURN = "scheduled EEPROM caller return"


def check_directories(rows: Rows) -> None:
    """Match directory reads, including partial and empty replies, to their sends."""
    task = 0x22B55000
    expected = []
    for path, lengths in (("i:/vol0/cfg", (1024, 384, 0)), ("i:/vol0/certs", (128, 0))):
        expected.extend([(18, path, 28, 28)] * 2)
        expected.append((8, path, 0, 0))
        expected.extend((16, "", 1024, size) for size in lengths)
        expected.append((9, "", 0, 0))
    requests = matching(rows, REQUEST, task=task)
    headers = matching(rows, HEADER, client=task)
    replies = matching(rows, REPLY, task=task)
    assert len(expected) == len(requests) == len(headers) == len(replies)
    sequence = []
    for spec, request, header, reply in zip(expected, requests, headers, replies, strict=True):
        assert (request["command"], request["path"], request["reply_capacity"], reply["second_bytes"]) == spec
        assert request["descriptor"] == header["descriptor"] and header["header_bytes"] == 72
        assert header["path_bytes"] == (len(request["path"]) + 1 if request["path"] else 0)
        assert header["worker"] == reply["worker"] == 0x22D3F000
        assert reply["first_bytes"] == 16 and reply["status"] == 0
        sequence.extend((request, header, reply))
    ordered(rows, *sequence, single(rows, "backup suspended", task=task, handle=4, state=5))


def check_log(rows: Rows, worker: int) -> None:
    """The logging task shares partition 9 with the I2C queue worker."""
    task = 0x22ADA000
    assert task != worker
    sends = matching(rows, LOG)
    replies = matching(rows, LOG_REPLY, task=task)
    assert len(sends) == len(replies) == 86
    sequence = []
    for send, reply in zip(sends, replies, strict=True):
        assert send["task"] == task and send["handle"] == 224 and send["length"] == 4164
        assert send["worker"] == reply["worker"] == 0x24C05000
        assert reply["request"] == 0x22AE2640 and reply["receive"] == 0x24C0F240
        assert reply["count"] == (8 if reply is replies[0] else 4) and reply["resume"] == 0x1780A28
        sequence.extend((send, reply))
    ordered(rows, *sequence)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    queue = load_rows(PRIOR)[0]
    launch = dispatch(load_rows(TASKS))

    def check(rows: Rows) -> None:
        check_callback([single(previous, OCCUPIED), *rows])
        check_directories(rows)
        check_log(rows, queue["worker"])
        before, after = check_attempt(rows, queue, previous[-1], 1, 0)
        assert not matching(rows, RETRYING)
        assert len(matching(rows, LOOKUP, task=after["fan"], name="pwrmgr_api")) == 24
        frames = matching(rows, FRAME)
        polls = matching(rows, POLL)
        assert len(frames) == len(polls) == 2
        for frame, poll in zip(frames, polls, strict=True):
            assert frame["task"] == poll["task"] == launch["child"] == queue["client"]
            assert (frame["pc"], frame["count"]) == (poll["pc"], poll["count"])
            check_stack(frame["frames"], launch["sp"], frame["sp"], False)
        assert polls[1]["pc"] == 0x17610 and polls[1]["count"] == 0
        _, sp, link, _ = frames[1]["frames"][1]
        returned = single(rows, RETURN, task=launch["child"], pc=link, result=1, sp=sp)
        assert rows[-1] is after
        ordered(rows, frames[0], polls[0], before, frames[1], polls[1], returned, after)

    controls = [(RETURN, key) for key in ("task", "pc", "sp", "result")]
    controls += [(FRAME, "sp"), (POLL, "count"), (REQUEST, "command"), (HEADER, "path_bytes"),
                 (LOG, "handle"), (LOG, "length"), ("backup suspended", "state")]
    verify(EXPECTED, "EEPROM_RETURN", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
