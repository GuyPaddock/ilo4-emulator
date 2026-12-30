"""Verify the populated cold schedule from the second PECI request to fan timer 407."""

import json
from collections.abc import Callable
from pathlib import Path
import sys

import check_fan_startup_trace as fan
import check_peci_domains_trace as domains
import check_thermal_workers_trace as thermal
import check_volume_timeout as first
from check_volume_chif import EXPECTED as CHIF
from check_volume_interface import HEALTH, Rows, load_rows, matching, ordered, single

EXPECTED = first.EXPECTED.with_name("volume-fan.ndjson.gz")
STAGES = ("PECI_DOMAINS", "THERMAL_WORKERS", "FAN_STARTUP")
STORE = "HEALTH fan record store"
LOCK = "HEALTH fan wait lock"
TABLE = "HEALTH fan wait index"
SUBMIT = "HEALTH thermal log submitted"


def recording(path: Path) -> Rows:
    """Read the three continuation reports in execution order."""
    reports = []
    publication = None
    with path.open() as stream:
        for line in stream:
            name, _, data = line.partition(" ")
            if name == "FAN_PUBLICATION":
                assert publication is None and not reports
                publication = list(map(int, data.split()))
            if name in STAGES:
                assert publication is not None
                reports.append(dict(stage=name, events=json.loads(data)))
    assert [report["stage"] for report in reports] == list(STAGES)
    reports[-1]["publication"] = publication
    return reports


def check_power_client(smif: Rows, prior: Rows, scan: Rows) -> None:
    """Identify the power client separately from the brownout worker it launches."""
    launch = single(smif, fan.SWITCH, partition=20, handle=86, operation=54)
    task = launch["task"]
    child = single(smif, "cold startup peer scheduled", task=launch["next_task"], name="brownout")
    assert child["task"] != task and child["entry"] == 0x3E270
    replies = matching(smif, fan.LOOKUP, task=task, name="hostService")
    assert len(replies) == 4
    ordered(smif, launch, *replies)
    turns = [r for r in smif if r.get("task") == task]
    fan.check_power_retries(turns[turns.index(replies[0]) - 2:], task)
    fan.check_power_retries(prior, task, idle_at=2)
    fan.check_power_retries(scan, task, idle_at=0)
    blocked = "timer blocked into idle"
    assert single(prior, blocked, task=task)["record"] == single(scan, blocked, task=task)["record"]


def check_domains(rows: Rows, prior: Rows, device: dict, registrations: Rows) -> None:
    """Relate both callbacks and the earlier CHIF publishers to CPU activation."""
    assert len(rows) == 4433
    domains.dispatches(rows, prior[-3], starts_count=775, switches=204)
    domains.peers(rows, populated=True)
    domains.check_scan(rows, device, prior[:-1], last_step=931, overshoot=4295)
    for attach in matching(rows, domains.ATTACH):
        queue = f'CHIF_SVC_MSGQ_{attach["number"]}'
        sent = single(registrations, "service queue registration submitted", name=queue, source=attach["source_handle"])
        reply = single(registrations, "service queue registration reply", name=queue, response_word=0, task=sent["task"])
        ordered(registrations, sent, reply)
    second = single(rows, domains.WAIT, alias=193)
    end = single(rows, domains.FINAL)
    wait = rows[rows.index(second) + 1:rows.index(end) + 1]
    first.check_clock(wait, second, prior[-1]["counter"], deliveries=570, alias=193, final_rounding=1)
    frame = single(rows, domains.FRAME, physical=0x22928000, address=0x6156BC8)
    previous = single(prior, domains.FRAME, physical=frame["physical"], address=0xA156BC8)
    assert frame["frame"] == previous["frame"] and frame["sp"] == previous["sp"]


def check_logs(rows: Rows) -> None:
    """Require each new log submission to match its own reply pair."""
    messages = matching(rows, SUBMIT)
    assert len(messages) == len({event["digest"] for event in messages}) == 67
    sequence = []
    for sent, page, reply in zip(messages, matching(rows, fan.LOG), matching(rows, fan.PROGRESS), strict=True):
        assert sent["task"] == page["task"] == HEALTH and sent["worker"] == page["server"]
        assert sent["length"] == 4164 and len(bytes.fromhex(sent["digest"])) == 32
        assert (sent["request"], sent["peer"]) == (page["rx"], page["tx"])
        sequence.extend((sent, page, reply))
    ordered(rows, *sequence)


def check_records(rows: Rows, baseline: dict, publication: list[int]) -> None:
    """Separate the table writes from the output probes and check ownership at the wait."""
    acquired, owned = matching(rows, fan.SEM)
    task = owned["task"]
    assert publication == [HEALTH, 0x64468, 87, acquired["record"], 0, 0]
    counts = single(rows, fan.COUNT, task=task)
    page = single(rows, fan.PAGE, task=task, local=0x1910BC, physical=0x2295D000, size=1, pc=0x33214)
    stores = matching(rows, STORE)
    assert len(stores) == 14 and baseline["count"] == len(baseline["offsets"]) == 7
    for ordinal, store in enumerate(stores):
        index, field = divmod(ordinal, 2)
        local = 0x18F000 + baseline["offsets"][index] + 92 + field
        assert store == dict(event=STORE, task=task, pc=(0x33214, 0x33220)[field], local=local, index=index,
                             field=92 + field, physical=page["physical"] + local % 4096, value=0)
    lookup = single(rows, fan.LOOKUP, task=task, name="pwrmgr_api")
    # The first unmapped store is witnessed before the mapping observation.
    ordered(rows, owned, counts, stores[0], page, *stores[1:], lookup)
    locks = matching(rows, LOCK)
    assert locks == rows[-4:-1] and [item["handle"] for item in locks] == [85, 86, 87]
    assert all(item["task"] == task for item in locks)
    assert [(item["depth"], item["owner"]) for item in locks] == [(0, 0), (0, 0), (1, task)]
    assert locks[-1]["record"] == owned["record"]
    table = single(rows, TABLE, task=task, counter=baseline["counter"] + 500001)
    assert rows[-1] is table
    for field in ("first", "count", "offsets", "registers", "table"):
        assert table[field] == baseline[field]


def check_fan(rows: Rows, workers: Rows, baseline: dict, publication: list[int]) -> None:
    """Check the parent's registration path, actual child entry and first timer."""
    assert len(rows) == 2301 and workers[-1]["parent"] == HEALTH
    drive = workers[-1]
    ready = fan.children(rows, drive)
    fan.peers(rows, drive, listener=90, prefix=0x6000000)
    fan.repeated_rom(rows, workers)
    fan.check_acquisition(rows[:-4], drive, ready)
    check_logs(rows)
    check_records(rows, baseline, publication)


def verify_changes(check: Callable[[Rows], None], rows: Rows, changes: list[tuple[str, str]]) -> int:
    """Check that each altered field is rejected independently of trace equality."""
    for event, field in changes:
        altered = rows.copy()
        index = next(i for i, row in enumerate(rows) if row["event"] == event)
        old = rows[index][field]
        value = old ^ 1 if isinstance(old, int) else [] if isinstance(old, list) else ""
        assert old != value
        altered[index] = dict(rows[index], **{field: value})
        try:
            check(altered)
        except AssertionError:
            continue
        raise AssertionError((event, field))
    return len(changes)


def main(log: Path | None) -> None:
    """Compare a replay or test the packaged evidence alone."""
    smif = load_rows(first.SMIF)[-1]["events"]
    prior = load_rows(first.EXPECTED)
    device = load_rows(first.peci.EXPECTED)[-1]["events"][-2]
    registrations = load_rows(CHIF)[-1]["events"]
    recorded = load_rows(EXPECTED)
    actual = recording(log) if log else recorded
    assert [report["stage"] for report in actual] == list(STAGES)
    scan, workers, child = (report["events"] for report in actual)
    publication = actual[-1]["publication"]

    def scan_check(rows: Rows) -> None:
        check_power_client(smif, prior, rows)
        check_domains(rows, prior, device, registrations)

    def fan_check(rows: Rows) -> None:
        check_fan(rows, workers, prior[-1], publication)

    scan_check(scan)
    thermal.check(workers, scan[-1])
    fan_check(child)
    changed = verify_changes(scan_check, scan, [
        (domains.WAIT, "alias"), (domains.WAIT, "target"), (domains.TICK, "counter"),
        (domains.ATTACH, "source_handle"), (domains.FRAME, "address"), (domains.FRAME, "physical"),
        (domains.FINAL, "reference"), (domains.READY, "entry"), (domains.BUSY, "active")])
    changed += verify_changes(fan_check, child, [
        (fan.INIT, "caller"), (fan.READY, "entry"), (SUBMIT, "request"), (SUBMIT, "length"),
        (fan.SEM, "record"), (fan.MODE, "value"), (fan.COUNT, "first"), (STORE, "index"),
        (STORE, "pc"), (STORE, "physical"), (STORE, "local"), (STORE, "field"), (STORE, "value"),
        (LOCK, "owner"), (TABLE, "registers"), (TABLE, "table"), (TABLE, "counter")])
    # Use equal-length substitutions so a mere event-count test cannot pass these controls.
    for index, replacement in (
        (-2, dict(child[-2], owner=0)),
        (-5, dict(child[-5], remaining_q32=0)),
        (child.index(matching(child, STORE)[-1]), dict(event="HEALTH fan output or release site", pc=0x20D90)),
    ):
        altered = child.copy()
        altered[index] = replacement
        try:
            fan_check(altered)
        except AssertionError:
            changed += 1
        else:
            raise AssertionError(replacement)
    power = single(smif, fan.SWITCH, partition=20, handle=86, operation=54)["task"]
    for event, field in ((fan.LOOKUP, "response_word"), ("timer blocked into idle", "record")):
        original = matching(scan, event, task=power)[0]
        altered = scan.copy()
        altered[scan.index(original)] = dict(original, **{field: 0})
        try:
            scan_check(altered)
        except AssertionError:
            changed += 1
        else:
            raise AssertionError(field)
    assert actual == recorded
    print(f"Verified {len(scan) + len(workers) + len(child)} observations through fan timer 407 and {changed} mutations.")


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    main(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
