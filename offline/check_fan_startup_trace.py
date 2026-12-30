"""Connect the original HEALTH parent and fan task through the first lookup wait."""

from collections import Counter
from pathlib import Path
import sys

from check_peci_clients_trace import verify
from check_peci_domains_trace import EXPECTED as DOMAINS
from check_peci_timeout_trace import EXPECTED as TIMEOUT
from check_sntp_trace import EXPECTED as SNTP
from check_peci_start_trace import (
    ACTIVATED, CALL, DELIVERY, LOOKUP, PREPARED, RESUME, Rows, SUPERVISOR,
    SWITCH, load_rows, matching, single,
)
from check_thermal_workers_trace import (
    EXPECTED as THERMAL, GROWTH, READY, WAIT, entry, ordered, registration,
)

EXPECTED = THERMAL.with_name("fan-startup.ndjson.gz")
SEM = "HEALTH fan semaphore"
MODE = "HEALTH fan mode"
COUNT = "HEALTH fan count result"
PAGE = "HEALTH platform page after reload"
INIT = "HEALTH parent initializer"
LOG = "HEALTH log reply page"
PROGRESS = "BLACKBOX reply progress"
SELECTOR = "HEALTH drive worker selector read"
RESULT = "HEALTH service lookup result"


def power_context() -> None:
    """Check which partition 20 task is still trying to contact the host service."""
    earlier = load_rows(SNTP)
    launch = single(earlier, SWITCH, partition=20, handle=86, operation=54)
    task = launch["task"]
    child = single(earlier, "cold startup peer scheduled", task=launch["next_task"], name="brownout")
    assert child["task"] != task and child["entry"] == 0x3E270
    host = single(earlier, LOOKUP, task=task, name="hostService", response_word=138)
    ordered(earlier, launch, host)
    for path in (TIMEOUT, DOMAINS):
        check_power_retries(load_rows(path), task)


def check_power_retries(rows: Rows, task: int, *, idle_at: int | None = None) -> None:
    """Check four failed host lookups, including any wait that directly enters Idle."""
    segment = [e for e in rows if e.get("task") == task]
    assert len(segment) == 24
    for attempt in range(4):
        first, send, reply, resumed, wait, delay = segment[attempt * 6:(attempt + 1) * 6]
        assert first["event"] == resumed["event"] == RESUME
        assert first["partition"] == resumed["partition"] == 20
        assert (send["event"], send["handle"], send["operation"]) == (SWITCH, 5, 152)
        assert (reply["event"], reply["name"], reply["response_word"]) == (LOOKUP, "hostService", 138)
        if attempt == idle_at:
            assert (wait["event"], wait["handle"], wait["remaining_q32"]) == ("timer blocked into idle", 47, 1 << 29)
            assert (delay["event"], delay["handle"], delay["operation"]) == ("idle clock delivery", 47, 153)
        else:
            assert (wait["event"], wait["handle"], wait["operation"]) == (SWITCH, 47, 153)
            assert (delay["event"], delay["handle"], delay["remaining_q32"]) == (WAIT, 47, 1 << 29)


def children(rows: Rows, drive: dict) -> dict:
    """Verify five new launches and match each handle to its own kernel exchange."""
    parent = drive["parent"]
    ready = matching(rows, READY)
    assert [(e["name"], e["handle"], e["entry"]) for e in ready] == [
        ("encrypt_bmic", 308, 0x63B8C), ("mc_poll", 328, 0x703D0), ("ocsd", 348, 0x54FD4),
        ("cpu_crash", 371, 0x436B0), ("fan", 388, 0x390D0)]
    assert [e["priority"] for e in matching(rows, ACTIVATED)] == [127] * 5
    for child, before in zip(ready, (318, 338, 358, 379, 398), strict=True):
        registration(rows, parent, child)
        growth = single(rows, GROWTH, before=before, after=before + 4)
        assert growth["handles"] == list(range(before + 1, before + 5))
        delivery = single(rows, DELIVERY, child=child["child"])
        for index, ref in enumerate(delivery["transfers"]):
            assert ref["owner"] == growth["namespace"] and ref["received"] == before + index + 1
            assert ref["reference"] == growth["first"] + 64 * index
        ordered(rows, single(rows, PREPARED, child=child["child"]), growth, delivery, child)
    bmic, poll, ocsd, crash, fan = ready
    entry(rows, drive, 0x7E490, 0x4AC3C, 64)
    entry(rows, bmic, 0x9B234, 0x63BC8, 44)
    entry(rows, poll, 0x7E490, 0x703EC, 2204, 20)
    entry(rows, ocsd, 0x51F1C, 0x54FFC, 84)
    entry(rows, crash, 0x9B8F4, 0x436C8, 380)
    entry(rows, fan, 0x9B1D0, 0x39104, 60)
    sites = matching(rows, INIT, task=parent)
    assert [(e["caller"], e["pc"]) for e in sites] == [
        (0x1579C, 0x70434), (0x157A0, 0x56954), (0x157A4, 0x438E4), (0x157A8, 0x3EFAC)]
    assert len({e["sp"] for e in sites}) == 1
    ordered(rows, bmic, sites[0], poll, sites[1], ocsd, sites[2], crash, sites[3], fan)
    return fan


def peers(rows: Rows, drive: dict, *, listener: int = 91, prefix: int = 0xC000000) -> None:
    """Match the board input, endpoint exchange and repeated parent log replies."""
    selector = single(rows, SELECTOR, task=drive["child"], physical=0x80200070, pc=0x834B4, value=0)
    ref = single(rows, "provider client reference", task=drive["child"], kind=2)
    initial, sent = matching(rows, "provider client send", task=drive["child"], request=ref["tx"],
                  handle=listener, peer=ref["rx"], worker=ref["worker"], name="iLOEvents")
    delay = single(rows, WAIT, task=ref["worker"], handle=167, remaining_q32=429496)
    backlog = single(rows, "event backlog checked", worker=ref["worker"], receive=ref["rx"],
                     client=0, request=0, waiting=0)
    assert rows[rows.index(delay) + 1] is backlog
    ordered(rows, initial, delay, backlog, selector, ref, sent)
    replies = matching(rows, PROGRESS)
    assert Counter(e["count"] for e in replies) == {4: 62, 8: 5}
    for page, reply in zip(matching(rows, LOG), replies, strict=True):
        assert page["task"] == drive["parent"] and page["server"] == reply["task"]
        assert (page["prefix"], page["physical"]) == (prefix, 0x22928000)
        assert page["cursor"] >> 12 == 0x156 and reply["capacity"] == 2120
        assert (page["tx"], page["rx"]) == (reply["tx"], reply["rx"])
        ordered(rows, page, reply)
    host = single(rows, LOOKUP, name="hostService", response_word=138)
    result = single(rows, RESULT, task=host["task"], name="hostService", pointer=0x79784, result=138)
    ordered(rows, host, result)


def repeated_rom(rows: Rows, previous: Rows) -> None:
    """Follow millbrook's two replies across the drive activation boundary."""
    first = single(previous, "PECI ROM request paired", handle=201)
    second = single(rows, "PECI ROM request paired", handle=201)
    assert first["task"] == second["task"] and first["worker"] == second["worker"]
    replies = matching(rows, "PECI ROM reply paired")
    copies = matching(rows, "native single-page service copy", reply=1)
    stores = matching(rows, "HEALTH ROM destination stores")
    for sent, reply, copy, written in zip((first, second), replies, copies, stores, strict=True):
        assert sent["task"] == reply["client"] == copy["worker"] == written["task"]
        assert sent["worker"] == reply["task"] == copy["task"]
        assert sent["request"] == copy["rx"] == written["rx"] and sent["receive"] == copy["tx"] == written["tx"]
        assert reply["fields"] == [2, 0, 1] and reply["destination"] == sent["caller"] + 32
        assert (copy["length"], copy["declared"], written["written"], written["counts"]) == (280, 52, 52, [52, 280])
        ordered(rows, reply, copy, written)
    ordered(rows, stores[0], second, single(rows, "PECI ROM request delivered"), replies[1])


def reject_interrupted_pass(rows: Rows, drive: dict) -> None:
    """Reject a stale owner, fabricated output, misplaced wait and incorrect timer."""
    for scenario in ("owner", "output", "wait", "interval"):
        altered = [row.copy() for row in rows]
        if scenario == "owner":
            matching(altered, SEM)[1]["owner"] = 0
        elif scenario == "output":
            altered.insert(-1, dict(event="HEALTH fan output or release site", pc=0x20D90))
        elif scenario == "wait":
            altered[-1], altered[-2] = altered[-2], altered[-1]
        else:
            altered[-1]["remaining_q32"] += 1
        try:
            check(altered, drive)
        except AssertionError:
            continue
        raise AssertionError(scenario)


def check(rows: Rows, drive: dict) -> None:
    """Require real dispatch, semaphore ownership, count reads and a native timer wait."""
    assert len(rows) == 2080
    ready = children(rows, drive)
    peers(rows, drive)
    check_acquisition(rows, drive, ready)


def check_acquisition(rows: Rows, drive: dict, ready: dict) -> None:
    """Link the child to the first semaphore acquisition and service timer."""
    task = ready["child"]
    call = single(rows, CALL, child=task, r0=4)
    before, after = matching(rows, SEM, task=task)
    assert (before["pc"], before["depth"], before["owner"]) == (0x39114, 0, 0)
    assert (after["pc"], after["depth"], after["owner"]) == (0x39118, 1, task)
    assert before["record"] == after["record"] and before["handle"] == after["handle"] == 87
    acquired = single(rows, SUPERVISOR, partition=8, operation=153, handle=87, status=0)
    mode = single(rows, MODE, task=task, pc=0x391C0, value=2)
    mapped = single(rows, PAGE, task=task, local=0x190F48, physical=0x2295C000, size=2, pc=0x9DD70)
    counts = single(rows, COUNT, task=task, pc=0x9DD88, first=0, second=0, total=0)
    assert not matching(rows, "HEALTH fan output or release site")
    lookup = single(rows, LOOKUP, task=task, name="pwrmgr_api", response_word=138)
    parallel = single(rows, LOOKUP, task=drive["parent"], name="pwrmgr_api", response_word=138)
    returned = single(rows, RESULT, task=task, name="pwrmgr_api", pointer=0x838BC, result=138)
    armed = single(rows, SUPERVISOR, partition=8, handle=407, operation=70, status=0)
    switch = single(rows, SWITCH, task=task, handle=407, operation=153, state=21, next_task=drive["parent"])
    wait = single(rows, WAIT, task=task, handle=407, remaining_q32=1 << 29)
    assert wait is rows[-1]
    ordered(rows, ready, single(rows, RESUME, task=task, entry=0x390D0), call, before, acquired,
            after, mode, mapped, counts, lookup, parallel, returned, armed, switch, wait)


if __name__ == "__main__":
    power_context()
    prior = load_rows(THERMAL)
    changes = [(PREPARED, "state"), (DELIVERY, "tx"), (GROWTH, "before"), (ACTIVATED, "priority"),
               (READY, "entry"), (CALL, "pc"), (INIT, "caller"), (LOG, "physical"), (PROGRESS, "count"),
               ("event backlog checked", "waiting"), (SELECTOR, "value"), (RESULT, "result"), (SEM, "record"), (SEM, "depth"), (SEM, "owner"),
               (MODE, "value"), (PAGE, "physical"), (COUNT, "first"), (COUNT, "second"), (COUNT, "total")]
    log = sys.argv[1] if len(sys.argv) == 2 else None
    verify(EXPECTED, "FAN_STARTUP", lambda rows: check(rows, prior[-1]), changes, log)
    saved = EXPECTED.with_name("fan-publication.log").read_text().splitlines()
    if log:
        with Path(log).open() as stream:
            observed = [line.strip() for line in stream if line.startswith(("FAN_PUBLICATION ", "RELOAD_CASE "))]
        assert [line.split()[0] for line in observed] == [
            "FAN_PUBLICATION", "RELOAD_CASE", "FAN_PUBLICATION", "RELOAD_CASE", "FAN_PUBLICATION"]
        assert observed[::2] == saved
    saved_rows = load_rows(EXPECTED)
    repeated_rom(saved_rows, prior)
    reject_interrupted_pass(saved_rows, prior[-1])
    print("Matched both millbrook replies and rejected four changes to ownership, output and the final wait.")
    witness = matching(saved_rows, SEM)[0]
    assert len(saved) == 3
    for line in saved:
        tag, *publication = line.split()
        assert tag == "FAN_PUBLICATION"
        assert list(map(int, publication)) == [prior[-1]["parent"], 0x64468, 87, witness["record"], 0, 0]
    print("Matched the initial semaphore publication in three reload branches to the scheduled fan worker.")
