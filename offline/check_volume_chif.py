"""Follow CHIF registration and HEALTH's platform pages across the populated schedule."""

import json
from pathlib import Path
import sys

import check_chif_log as logging
import check_handler_trace as handler
import check_smif_transfer_trace as transfer
import check_whea_trace as whea
from check_volume_events import EXPECTED as RELOAD, REBUILD
from check_volume_smif import (
    EXPECTED as SMIF, HEALTH, LOOKUP, RESUME, SAMPLE, Rows, load_rows,
    matching, ordered, redact_xeplat, single,
)

EXPECTED = SMIF.with_name("volume-chif.ndjson.gz")


def recording(path: Path) -> Rows:
    """Read the two common stages and both modeled record layouts.

    Args:
        path: Fresh run with all four reports.

    Returns:
        Ordered stages without raw message bytes.
    """
    with path.open() as stream:
        commands, = (json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("SMIF_TRANSFER "))
    cases = [
        dict(stage="logging", events=logging.read_log(path)),
        dict(stage="handler", events=handler.read_log(path)),
        *whea.read_log(path),
        dict(offset=whea.OFFSET, events=commands),
    ]
    for case in cases:
        redact_xeplat(case["events"])
    return cases


def check_logs(previous: Rows, log: Rows, service: Rows) -> None:
    """Check queue clients and the direct BLACKBOX exchanges in this schedule.

    Args:
        previous: Prior queue consumers and pending filesystem request.
        log: Simulated store through the CHIF parent returning to its constructor.
        service: Observations from construction to binding.
    """
    logging.check(previous, log)
    mail, syslog = matching(previous, "log queue consume")
    first, second = matching(log, "aliased semaphore wait")
    assert (first["task"], first["handle"], first["selected"]) == (mail["task"], 104, syslog["task"])
    assert (second["task"], second["handle"]) == (syslog["task"], 102)
    assert first["semaphore"] != second["semaphore"] and first["request"] != second["request"]
    file_read, close = matching(log, "PJFS client reply completed", task=syslog["task"])
    last = single(log, "partition 37 filesystem request", task=syslog["task"], command=9)
    handoff = single(log, "log client yielded", task=syslog["task"], handle=84)
    ordered(log, file_read, last, close, handoff, first, second)
    worker = single(log, handler.SCHEDULE, name="chif_blackbox_logging")["task"]
    pieces = matching(service, "CHIF split request")
    assert len(pieces) == 7 and not matching(service, "CHIF log queued")
    for item in pieces:
        assert item["task"] == worker and item["local"] == 0xAFF4
        assert item["physical"] == [0x22CCEFF4, 0x22CCD000] and item["lengths"] == [12, 20]
    sends = matching(service, "resumed client BLACKBOX delivery", task=worker)
    replies = [r for r in service if r["event"] in ("resumed client BLACKBOX reply", "CHIF split direct reply")
               and r["task"] == worker]
    assert len(sends) == len(replies) == 16
    assert [i for i, r in enumerate(replies) if r["event"] == "CHIF split direct reply"] == [2, 7]
    assert len({(r["request"], r["receive"], r["worker"]) for r in replies}) == 1
    assert [r["count"] for r in replies] == [4, 4, 8, 4, 4] * 3 + [4]
    for send, reply in zip(sends, replies, strict=True):
        assert send["handle"] == 110 and send["length"] == 4164 and send["worker"] == reply["worker"]
        if reply["event"] == "CHIF split direct reply":
            assert reply["local"] == 0xAFF8 and reply["lengths"] == [8, 8]
    ordered(service, *(row for pair in zip(sends, replies, strict=True) for row in pair))


def check_service(log: Rows, rows: Rows) -> None:
    """Distinguish posting the SMIF receive from HEALTH acquiring its reference.

    Args:
        log: Observations ending before handler construction.
        rows: CHIF and HEALTH observations through the lookup.
    """
    parent = log[-1]["task"]
    assert rows[0]["prefix"] == log[-1]["prefix"]
    posted = single(rows, "SMIF receive posted")
    startup = rows[:rows.index(posted) + 1]
    positions = {id(row): i for i, row in enumerate(startup)}

    def index(row: dict) -> int:
        """Locate a particular observation in the startup sequence.

        Args:
            row: Event to locate.
        """
        return positions[id(row)]

    wait = handler.check_handler(startup, parent, index)
    handler.check_service(startup, parent, wait, index, populated=True)
    request = single(rows, "xeplat received request", task=parent, payload_bytes=12)
    reply = single(rows, "xeplat native platform reply copied", task=parent, reply_bytes=40)
    assert (request["request"], request["receiver"]) == (reply["request"], reply["receiver"])
    media, health = matching(rows, LOOKUP, name="smif_service")
    assert (media["partition"], media["handle"], health["handle"]) == (7, 97, 100)
    assert media["response_word"] == health["response_word"] == 0
    assert media["target"] == health["target"] and media["reference"] != health["reference"]
    ordered(rows, request, posted, reply, single(rows, "HEALTH SMIF timer elapsed"), media, health)
    assert not matching(rows, "SMIF command submitted") and not matching(rows, "synthetic ASM layout")


def check_table(reload: Rows, previous: Rows, rows: Rows) -> None:
    """Compare every sampled table to the unlock state and preceding SMIF wake.

    Args:
        reload: Populated reload containing the native count change.
        previous: Trace through the proposed CHIF store.
        rows: Continuation through the pending interface handoff.
    """
    released = single(reload, REBUILD, pc=0x699C8)
    before = matching(previous, SAMPLE, task=HEALTH)[-1]
    registered = single(rows, SAMPLE, task=HEALTH, stage="SMIF registration")
    bound = single(rows, SAMPLE, task=HEALTH, stage="SMIF binding")
    record = single(rows, "SMIF directory record verified")
    ready = single(rows, "SMIF receive posted", task=record["task"])
    link = single(rows, LOOKUP, task=HEALTH, name="smif_service", response_word=0)
    assert ready["peer"] == record["peer"] and link["target"] == record["endpoint"]
    ordered(rows, record, registered, ready, link, bound)
    end = single(rows, SAMPLE, task=HEALTH, stage="interface handoff")
    assert end is rows[-1] and rows[-2]["event"] == "HEALTH interface handoff pending"
    samples = matching(rows, SAMPLE)
    assert [s["stage"] for s in samples] == ["SMIF registration", "SMIF wake", "SMIF binding", "interface handoff"]
    assert registered["counter"] == 43274542 and bound["counter"] == end["counter"] == 43280291
    counter = before["counter"]
    for sample in [before, *samples]:
        assert sample["task"] == HEALTH and sample["counter"] >= counter
        assert sample["first"] == 1 and sample["count"] == released["count"] == 7
        assert sample["offsets"] == released["offsets"][1:8]
        assert sample["table"] == released["table"]
        assert sample["registers"] == released["registers"] == [16, 17, 18, 19, 20, 21, 0]
        counter = sample["counter"]


def check_client(previous: Rows, rows: Rows) -> None:
    """Verify the timer chain and the nested directory response across two pages.

    Args:
        previous: Earlier SMIF waits ending before the device store.
        rows: Continuation from the modeled store to HEALTH.
    """
    pending = matching(previous, "HEALTH SMIF timer pending", task=HEALTH)[-1]
    waits = [pending, *matching(rows, "HEALTH SMIF timer pending", task=HEALTH)]
    wakes = matching(rows, "HEALTH SMIF timer elapsed", task=HEALTH)
    samples = matching(rows, SAMPLE, task=HEALTH, stage="SMIF wake")
    replies = matching(rows, LOOKUP, task=HEALTH, name="smif_service")
    assert pending["attempt"] == 4 and replies
    counter = matching(previous, SAMPLE, task=HEALTH)[-1]["counter"]
    for number, (wait, wake, sample, reply) in enumerate(zip(waits, wakes, samples, replies, strict=True)):
        assert wait["attempt"] == wake["attempt"] == 4 + number
        assert wait["timer"] == wake["timer"] == pending["timer"]
        assert wait["frame"] == wake["frame"] == pending["frame"]
        assert wait["deadline"] - wait["now"] == 1 << 29
        assert wake["deadline"] == wake["now"] == wait["deadline"]
        assert sample["counter"] == wake["counter"] == counter + 125000
        assert wait["descriptor"] == reply["descriptor"] == pending["descriptor"]
        assert reply["response_word"] == (0 if reply is replies[-1] else 138)
        ordered(rows, sample, wake, reply)
        if number:
            ordered(rows, replies[number-1], wait, sample)
        counter = wake["counter"]
    page = single(rows, "HEALTH SMIF reply page", task=HEALTH)
    link = replies[-1]
    assert link["first_page"] != link["second_page"] == page["physical"]
    assert page["local"] == 0x15605C and link["cursor"] == page["local"] + 16
    resumed = single(rows[rows.index(wakes[-1]):], RESUME, task=HEALTH)
    assert resumed["entry"] == pending["frame"][1]
    ordered(rows, wakes[-1], resumed, page, link)


def check_exchange(service: Rows, zero: Rows, commands: Rows) -> None:
    """Validate both layout branches and the two completed SMIF clients.

    Args:
        service: Bindings preceding the shared memory comparison.
        zero: Unchanged memory through the first unmapped load.
        commands: Modeled offset through the pending interface handoff.
    """
    whea.check_input(zero, commands)
    whea.check_records(commands)
    assert not matching(zero, "SMIF reply delivered")
    first, second = matching(zero, "SMIF command submitted")
    assert first["name"] == "embmedia_service" and second["name"] == "eh_intf_daemon"
    assert single(zero, "SMIF queued")["task"] == second["task"]
    post = single(service, "SMIF receive posted")
    bindings = matching(service, LOOKUP, name="smif_service", response_word=0)
    transfer.check_calls(commands[:-1], post, bindings, populated=True)
    media = first["task"]
    lookup = single(commands, LOOKUP, task=media, name="BLACKBOX", response_word=0)
    send = single(commands, "pending peer send", task=media)
    assert (send["slot"], send["endpoint"], send["handle"]) == (lookup["reference"], lookup["target"], 109)
    assert send["selected"] == second["task"] == HEALTH
    blocked = single(commands, handler.SWITCH, task=media, operation=152, handle=109, state=21)
    resumed = single(commands, "SMIF client resumed", task=HEALTH)
    ordered(commands, lookup, blocked, send, resumed)
    assert not matching(commands[commands.index(send):], RESUME, task=media)


def check(reload: Rows, previous: Rows, cases: Rows) -> None:
    """Connect publication, service readiness, modeled layouts and client lookup.

    Args:
        reload: Earlier released index and aliases.
        previous: Populated zero-input CHIF observations.
        cases: Logging, handler and the two layout trajectories.
    """
    log_case, handler_case, blank, offset = cases
    assert (log_case["stage"], handler_case["stage"]) == ("logging", "handler")
    assert (blank["offset"], offset["offset"]) == (0, whea.OFFSET)
    log, service, zero, mapped = [case["events"] for case in cases]
    check_logs(previous, log, service)
    check_service(log, service)
    check_client(previous, service)
    check_exchange(service, zero, mapped)
    check_table(reload, previous, service + mapped)


def controls(reload: Rows, previous: Rows, cases: Rows) -> int:
    """Test the cross-stage checks without comparing to an expected recording.

    Args:
        reload: Original populated reload.
        previous: Observations before the proposed CHIF store.
        cases: Fresh or archived schedules.

    Returns:
        Number of independently rejected corruptions.
    """
    probes = (
        ("simulated CHIF register write", {}, "value", 0),
        ("native CHIF startup notice delivered", {}, "words", 0),
        ("CHIF handler constructor", {}, "entry", 0),
        ("CHIF handler records ready", {}, "digest", ""),
        ("SMIF worker constructor", {}, "priority", 0),
        ("SMIF service entry", {}, "request", 392),
        ("SMIF directory record verified", {}, "endpoint", 0),
        ("SMIF receive posted", {}, "capacity", 392),
        (SAMPLE, {"stage": "SMIF registration"}, "table", ""),
        ("CHIF UEFI reply", {}, "status", 1),
        ("CHIF unmapped record", {}, "descriptor", 1),
        ("CHIF record store", {}, "width", 2),
        ("CHIF split direct reply", {}, "lengths", [16]),
        ("CHIF split request", {}, "physical", []),
        ("aliased semaphore wait", {}, "handle", 0),
        ("SMIF peer pages", {"operation": 152}, "pages", []),
        ("SMIF delivered", {"task": HEALTH}, "lengths", [3148]),
        ("SMIF reply delivered", {"task": HEALTH}, "digest", ""),
        ("SMIF client resumed", {"task": HEALTH}, "request", 0),
        ("SMIF channel selected", {"client": HEALTH}, "channel", 18),
        ("pending peer send", {"handle": 109}, "endpoint", 0),
        ("HEALTH interface handoff pending", {}, "state", 0),
        (SAMPLE, {"stage": "interface handoff"}, "count", 0),
        ("HEALTH SMIF timer elapsed", {}, "attempt", 2),
        ("HEALTH SMIF timer elapsed", {}, "deadline", 0),
        ("HEALTH SMIF reply page", {}, "physical", 0),
        (LOOKUP, {"task": HEALTH, "name": "smif_service", "response_word": 0}, "target", 0),
        (SAMPLE, {"stage": "SMIF binding"}, "registers", [0] * 7),
        (SAMPLE, {"stage": "SMIF binding"}, "offsets", []),
    )
    for label, fields, key, value in probes:
        target = next(row for case in cases for row in matching(case["events"], label, **fields))
        assert target[key] != value
        changed = []
        for case in cases:
            rows = [dict(row, **{key: value}) if row is target else row for row in case["events"]]
            changed.append(dict(case, events=rows))
        try:
            check(reload, previous, changed)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {label} {key}")
    return len(probes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    reload, pair, expected = map(load_rows, (RELOAD, SMIF, EXPECTED))
    assert pair[-1]["sample"] == 0
    previous = pair[-1]["events"]
    actual = recording(Path(sys.argv[1])) if len(sys.argv) == 2 else expected
    check(reload, previous, actual)
    rejected = controls(reload, previous, actual)
    assert actual == expected
    print(f"Verified populated CHIF through {sum(len(c['events']) for c in actual)} events "
          f"and rejected {rejected} mutations.")
