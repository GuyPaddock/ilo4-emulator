"""Follow seven local calls into receive reposts, then three multi-page IPC round trips."""

import sys

from check_dvi_services import CLOCK, EXPECTED as DVI, RETURN
from check_fan_deadline import pending_wait, rearmed_wait
from check_fan_rearm import EXPECTED as REARM
from check_peci_clients_trace import RESUME, SWITCH, verify
from check_service_post import EXPECTED as PRIOR, LOOKUP, POST, PUBLISHER
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("task-monitor.ndjson.gz")
MONITOR = 0x240B5000
CLIENT = 0x2518D000
CALL = "monitor call completed"
BOARD = "exploratory svcsILO board write"
TIMER = "native peer timer wait"
COPY = "partition 19 service copy"
LOG = "partition 19 BLACKBOX delivery"
REPLY = "initial task supervisor reply"


def calls(rows: Rows, prior: Rows, post: dict) -> None:
    targets = [(68, 295, 268), (67, 73, 12), (84, 106, 4), (116, 117, 4620),
               (122, 123, 16456), (94, 95, 4116), (152, 153, 4360)]
    probes = matching(rows, CALL, task=MONITOR)
    assert len(probes) == len(targets) and len({p["request"] for p in probes}) == 1
    assert len({p["receive"] for p in probes}) == len(targets)
    write = single(rows, BOARD, task=MONITOR, pc=0x1ED18, size=1, physical=0xC0000096, value=5)
    sleep = single(rows, TIMER, task=MONITOR, handle=78, remaining_q32=5 << 32)
    reposts = []
    for i, (probe, (handle, service, capacity)) in enumerate(zip(probes, targets, strict=True)):
        assert (probe["handle"], probe["capacity"], probe["declared"]) == (403 + i, capacity, 13)
        assert probe["copied"] == min(capacity, 13)
        result = single(rows, REPLY, partition=25, handle=403 + i, operation=152, status=0)
        ordered(rows, probe, result, probes[i + 1] if i + 1 < len(probes) else write)
        start = next(j for j, r in enumerate(rows) if r["event"] == RESUME and r["task"] == probe["worker"])
        end = next(j for j in range(start + 1, len(rows)) if rows[j]["event"] == RESUME)
        reposts.append(single(rows[start:end], REPLY, operation=59, handle=handle, r3=service, status=0))
    assert probes[0]["receive"] == single(prior, "iLOService paired and queued receives")["queued"]
    assert probes[3]["endpoint"] == single(prior, LOOKUP, name="secmgr_config")["target"]
    assert (probes[4]["endpoint"], probes[4]["receive"]) == (post["endpoint"], post["record"])
    ordered(rows, *probes, write, sleep, *reposts)


def transactions(rows: Rows, post: dict) -> None:
    copies = matching(rows, COPY)
    reposts = matching(rows, POST)
    assert len(copies) == 6 and reposts == [post] * 4
    request = copies[0]["tx"]
    for i, copy in enumerate(copies):
        assert copy["endpoint"] == post["endpoint"] and copy["peer"] == post["retained"]
        assert copy["reference"] == copies[0]["reference"]
        if i % 2:
            assert (copy["sender"], copy["receiver"]) == (PUBLISHER, CLIENT)
            assert (copy["tx"], copy["rx"]) == (post["record"], request)
            assert copy["split"] == [1880]
        else:
            assert (copy["sender"], copy["receiver"]) == (CLIENT, PUBLISHER)
            assert (copy["tx"], copy["rx"]) == (request, post["record"])
            assert copy["split"] == [328, 4096, 4096, 4096, 3840]
        assert copy["length"] == sum(copy["split"]) == 4 * copy["stores"]
    sequence = [reposts[0], copies[0]]
    sends = matching(rows, LOG, task=PUBLISHER, handle=126, length=4164)
    replies = matching(rows, RETURN, task=PUBLISHER)
    assert len(sends) == len(replies) == 7
    for i, (sent, reply) in enumerate(zip(sends, replies, strict=True)):
        assert all(sent[k] == reply[k] for k in ("worker", "request", "receive"))
        assert reply["count"] == (4 if i else 8)
        sequence.extend([sent, reply])
    ordered(rows, *sequence, copies[1], reposts[1], copies[2], copies[3], reposts[2], copies[4], copies[5], reposts[3])


def check(rows: Rows, prior: Rows, arm: dict, earlier: Rows, previous: Rows) -> None:
    post = single(prior, POST, task=PUBLISHER, index=224)
    assert len(matching(rows, RESUME)) == 52 and len(matching(rows, CLOCK)) == 13
    assert all("path" not in r and "digest" not in r for r in rows)
    calls(rows, prior, post)
    transactions(rows, post)
    assert rows[-2]["event"] == SWITCH and rows[-2]["next_task"] == 0x240A9000
    _, gap = rearmed_wait(arm, earlier, previous + prior + rows)
    assert gap == 292019121


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(PRIOR)
    previous = load_rows(REARM) + load_rows(DVI)
    arm, earlier = pending_wait()
    controls = [(CALL, "handle"), (CALL, "copied"), (CALL, "receive"), (BOARD, "value"),
                (TIMER, "remaining_q32"), (POST, "record"), (COPY, "stores"), (COPY, "endpoint"),
                (COPY, "tx"), (LOG, "receive"), (RETURN, "count")]
    verify(EXPECTED, "TASK_MONITOR", lambda rows: check(rows, prior, arm, earlier, previous), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
