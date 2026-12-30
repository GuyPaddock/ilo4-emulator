"""Check HEALTH child scheduling and GPIO queue ownership on the populated replay."""

from pathlib import Path
import sys

import check_health_interface_trace as interface
from check_gpio_queue_trace import WAIT
from check_volume_chif import EXPECTED as CHANNEL, HEALTH, SAMPLE, Rows, load_rows, matching, ordered, single
from check_health_interface_trace import RESUME, SUPERVISOR, SWITCH

EXPECTED = CHANNEL.with_name("volume-interface.ndjson.gz")
SEND = "pending peer send"
DELIVERY = "media queued log delivered"
REPLY = "media queued log reply"


def check_media(previous: Rows, rows: Rows) -> None:
    """Follow a pending media log through two replies and another queued request.

    Args:
        previous: Channel exchange through HEALTH's first child handoff.
        rows: Interface schedule through the GPIO request.
    """
    original = single(previous, SEND, handle=109)
    media = original["task"]
    blocked = single(previous, SWITCH, task=media, handle=109, operation=152)
    calls = matching(rows, SEND, task=media)
    deliveries = matching(rows, DELIVERY)
    answers = matching(rows, REPLY)
    switches = matching(rows, SWITCH, task=media)
    resumes = matching(rows, RESUME, task=media)
    assert [call["selected"] for call in calls] == [previous[-1]["child"], HEALTH]
    assert [answer["count"] for answer in answers] == [8, 4]
    assert len({d["digest"] for d in deliveries}) == 2
    assert len({(d["worker"], d["receive"]) for d in deliveries + answers}) == 1
    sequence = []
    for received, reply, resume, switch, call in zip(deliveries, answers, resumes, switches, calls, strict=True):
        assert received["task"] == reply["task"] == media and received["length"] == 4164
        assert received["request"] == reply["request"] == original["request"]
        assert reply["lengths"] == [16]
        for row, operation in ((received, 59), (reply, 66)):
            status = rows[rows.index(row) + 1]
            assert status["event"] == SUPERVISOR and status["partition"] == 34
            assert (status["handle"], status["operation"], status["status"]) == (127, operation, 0)
        assert resume["entry"] == blocked["resume"] and resume["partition"] == 7
        assert (switch["handle"], switch["operation"], switch["state"]) == (109, 152, 21)
        assert switch["next_task"] == call["selected"]
        assert call == dict(original, selected=call["selected"])
        sequence.extend((received, reply, resume, switch, call))
        blocked = switch
    ordered(rows, *sequence, rows[-1])


def check(previous: Rows, rows: Rows) -> None:
    """Check child execution, paired caller ownership and the released index.

    Args:
        previous: Populated SMIF transfer including the final index observation.
        rows: Interface report including the two snapshots at GPIO submission.
    """
    interface.check(rows[:-2], previous[:-1])
    check_media(previous[:-1], rows[:-2])
    request, pair, table = rows[-3:]
    assert pair is single(rows, WAIT)
    assert request["handle"] == 143
    assert all(pair[k] == request[k] for k in ("server", "head", "members"))
    assert (pair["src"], pair["dst"]) == (0x48B94, 0x1C6A0)
    assert 0 < pair["remaining_q32"] <= 214748364
    owners = {pair["client"], pair["worker"], pair["tx"], pair["rx"], pair["timer"], pair["server"]}
    assert len(owners) == 6 and not owners.intersection(m["request"] for m in request["members"])
    assert pair["client"] != HEALTH and pair["worker"] != HEALTH
    assert previous[-1]["event"] == SAMPLE and previous[-1]["stage"] == "interface handoff"
    assert table is single(rows, SAMPLE)
    assert table == dict(previous[-1], stage="GPIO queue")


def controls(previous: Rows, rows: Rows) -> int:
    """Exercise both the shared handoff checks and this schedule's ownership checks.

    Args:
        previous: Complete SMIF transfer.
        rows: Original interface report.

    Returns:
        Number of independent corruptions rejected.
    """
    shared = interface.controls(rows[:-2], previous[:-1])
    probes = (
        (DELIVERY, "request", 0), (DELIVERY, "length", 0),
        (REPLY, "worker", 0), (REPLY, "count", 4), (SEND, "remote", 0),
        (WAIT, "server", 0), (WAIT, "members", []), (WAIT, "remaining_q32", 0),
        (WAIT, "tx", rows[-3]["request"]), (WAIT, "src", 0),
        (SAMPLE, "counter", 0), (SAMPLE, "registers", []), (SAMPLE, "table", ""),
    )
    for event, field, value in probes:
        index = next(i for i, row in enumerate(rows) if row["event"] == event)
        assert rows[index][field] != value
        changed = rows.copy()
        changed[index] = dict(rows[index], **{field: value})
        try:
            check(previous, changed)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} {field}")
    return shared + len(probes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(CHANNEL)[-1]["events"]
    expected = load_rows(EXPECTED)
    actual = interface.read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else expected
    check(previous, actual)
    count = controls(previous, actual)
    assert actual == expected
    print(f"Verified {len(actual)} populated interface events and rejected {count} mutations.")
