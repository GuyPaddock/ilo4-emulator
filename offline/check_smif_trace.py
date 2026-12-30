"""Check HEALTH's SMIF lookup against the preceding SNTP checkpoint."""

import json
from pathlib import Path
import sys

from check_event_delivery import load_rows
from check_health_network_wait import LOOKUP, RESUME, SUPERVISOR, matching
from check_sntp_trace import EXPECTED as SNTP, Position, Rows, SWITCH

EXPECTED = SNTP.with_name("smif-start.ndjson.gz")
LABEL = "SMIF_START "


def read_log(path):
    with path.open() as stream:
        result = [json.loads(line[len(LABEL):]) for line in stream if line.startswith(LABEL)]
    return result


def check_branch(previous, rows, sample):
    switch, first = previous[-2:]
    health = first["task"]
    assert (first["event"], first["name"], first["response_word"]) == (LOOKUP, "smif_service", 138)
    assert switch["event"] == SWITCH and switch["task"] == health
    assert (rows[0]["event"], rows[0]["task"]) == (RESUME, switch["next_task"])
    prior_wake = matching(previous, "HEALTH SNTP timer elapsed", task=health)[-1]
    positions = {id(r): i for i, r in enumerate(rows)}

    def index(row):
        return positions[id(row)]

    check_retries(rows, first, prior_wake, index)
    check_chif(previous, rows, sample, index)
    check_queues(rows, index)


def check_retries(rows: Rows, first: dict, prior_wake: dict, index: Position, *, waits: int = 2) -> None:
    """Check the shared EH caller, retry reads and deadlines through a pending wait.

    Args:
        rows: Events following the first directory response.
        first: Directory response for the initial SMIF lookup.
        prior_wake: Most recent SNTP timer wake.
        index: Event positions by identity.
        waits: Number of posted timers in this schedule.
    """
    health = first["task"]
    lookups = [first] + matching(rows, LOOKUP, task=health, name="smif_service")
    reads = matching(rows, "runtime lookup result read", task=health)
    armed = matching(rows, "runtime lookup timer armed", task=health)
    pending = matching(rows, "HEALTH SMIF timer pending", task=health)
    elapsed = matching(rows, "HEALTH SMIF timer elapsed", task=health)
    code = matching(rows, "HEALTH SMIF retry instruction", task=health)
    for i, (lookup, read, arm, wait) in enumerate(zip(lookups, reads, armed, pending, strict=True)):
        compare = code[2 * i]
        assert (compare["pc"], compare["name"], compare["result"], compare["count"]) == (0x18818BC, 0x83CCC, 138, i)
        assert lookup["response_word"] == read["response_word"] == 138
        assert lookup["descriptor"] == first["descriptor"] == wait["descriptor"]
        assert read["pc"] == 0x17A3544 and read["local"] == first["descriptor"] + 20
        assert i == 0 or index(lookup) < index(read)
        assert index(read) < index(compare) < index(arm) < index(wait)
        assert arm["handle"] == 66 and arm["record"] == wait["timer"] == prior_wake["timer"]
        assert wait["attempt"] == i + 1 and wait["deadline"] - wait["now"] == arm["remaining_q32"] == 1 << 29
        if i < len(elapsed):
            wake, after = elapsed[i], code[2 * i + 1]
            assert wait["frame"] == wake["frame"] and wait["timer"] == wake["timer"]
            assert wait["attempt"] == wake["attempt"] and wait["deadline"] == wake["deadline"] == wake["now"]
            assert wake["counter"] - arm["board_counter"] == 125000
            assert (after["pc"], after["count"]) == (0x1881864, i)
            assert index(wait) < index(wake) < index(after) < index(lookups[i + 1])
    assert len(pending) == waits and len(elapsed) == waits - 1 and len(code) == 2 * waits - 1
    assert code[1]["result"] == 0 and code[1]["name"] == 0x83CCC
    assert code[0]["prefix"] != code[1]["prefix"] == code[2]["prefix"]
    for site in code:
        assert site["returns"] == [0x1881E14, 0x18821E0, 0x1882258, 0x83BE8, 0x2A9A0, 0x155D0, 0x17A3EE4]


def check_chif(previous, rows, sample, index):
    link, = matching(previous, LOOKUP, partition=11, name="SNTPService", response_word=0)
    task = link["task"]
    queued = matching(previous, "SNTPService request queued", task=task)[-1]
    request, = matching(rows, "SNTPService request delivered", sender=task)
    reply, = matching(rows, "SNTPService reply delivered", receiver=task)
    assert queued["handle"] == link["handle"] == 74
    assert request["receiver"] == reply["sender"]
    assert queued["request"] == request["tx"] == reply["rx"]
    assert request["rx"] == reply["tx"] and request["length"] == reply["length"] == 148
    wait = matching(rows, "HEALTH SMIF timer pending")[-1]
    resumed = matching(rows, RESUME, task=task)[0]
    assert index(wait) < index(request) < index(reply) < index(resumed)
    check_mapping(rows, task, sample, index)


def check_mapping(rows: Rows, task: int, sample: int, index: Position) -> None:
    """Bind all seven CHIF regions to the observed clear and pending store.

    Args:
        rows: CHIF continuation after its second SNTP reply.
        task: Initial CHIF task.
        sample: Synthetic halfword supplied at the conditional read.
        index: Event positions by identity in the original schedule.
    """
    resources = matching(rows, LOOKUP, task=task)
    assert [r["name"] for r in resources] == [
        "MR80000", "MR80200", "MRC0000", "MRD1000", "MRSHMW", "MR800F0", "MR82000"]
    assert all(r["response_word"] == 0 for r in resources)
    maps = matching(rows, SUPERVISOR, partition=11, operation=21)
    assert [(r["handle"], r["r3"]) for r in maps] == [
        (10, 75), (15, 76), (29, 77), (33, 78), (81, 80), (12, 82), (36, 84)]
    for i, (resource, binding) in enumerate(zip(resources, maps, strict=True)):
        assert binding["status"] == 0 and index(resource) < index(binding)
        if i + 1 < len(resources):
            assert index(binding) < index(resources[i + 1])
    load, = matching(rows, "CHIF register read", task=task)
    assert (load["pc"], load["physical"], load["size"], load["value"]) == (0x2D094, 0x800F0F12, 2, sample)
    calls = matching(rows, "CHIF startup instruction", task=task)
    assert [(r["pc"], r["r0"]) for r in calls] == ([(0x2D0A4, 1), (0x10134, 1)] if sample else [(0x10134, 0)])
    assert index(maps[-2]) < index(load) < index(calls[0]) <= index(calls[-1]) < index(resources[-1])
    clear, store = rows[-2:]
    assert clear["event"] == "CHIF shared buffer cleared" and clear["task"] == task
    assert (clear["length"], clear["stores"], clear["device_pages"]) == (7296, 1824, 4096)
    assert (clear["local"], clear["physical"], clear["alias"]) == (0x1000, 0x67FE0000, 0x27FE0000)
    assert clear["before"] == clear["after"]
    assert store["event"] == "CHIF device store pending" and store["task"] == task
    assert (store["pc"], store["local"], store["physical"]) == (0x1018C, 0x1F02050, 0x80200050)
    assert (store["value"], store["size"]) == (clear["alias"] | 4, 4)
    assert not matching(rows, "SMIF worker constructor") and not matching(rows, "SMIF service entry")


def check_queues(rows, index):
    received = check_publication(rows, index)
    for client, expected in zip(received, ((36, 91, 104), (37, 84, 102)), strict=True):
        handoff, = matching(rows, "log client yielded", task=client["task"])
        sleep, = matching(rows, "aliased semaphore wait", task=client["task"])
        assert (client["partition"], handoff["handle"], sleep["handle"]) == expected
        assert index(client) < index(handoff) < index(sleep)
    retained, = matching(rows, "json_dsp FYI binding retained")
    progress, = matching(rows, "FYI mapping progress", task=retained["task"])
    assert progress["mapped"] == 4 and progress["handle"] == 84
    assert retained["status"] == 37 and progress["local"] == retained["local"] == 0x20F000
    board, = matching(rows, "modeled peer board read")
    assert (board["partition"], board["pc"], board["physical"], board["value"]) == (48, 0x10DCC, 0xC00000A0, 0)


def check_publication(rows: Rows, index: Position) -> Rows:
    """Verify six producer pages and the reads through both client mappings.

    Args:
        rows: Ordered scheduler observations.
        index: Event positions by identity.

    Returns:
        The two consumer records in order.
    """
    sent = matching(rows, "log queue publish")
    assert [r["name"] for r in sent] == [
        "lcq_health", "lcq_ahs", "lcq_amail", "lcq_syslog", "lcq_live_logs", "lcq_snmp"]
    assert len({r["physical"] for r in sent}) == len({r["source"] for r in sent}) == 6
    assert len({r["task"] for r in sent}) == 1
    for record in sent:
        assert (record["partition"], record["pc"], record["stages"], record["stores"]) == (25, 0x4FE14, [137], 139)
        assert record["before"] != record["after"]
    received = matching(rows, "log queue consume")
    assert [r["name"] for r in received] == ["lcq_amail", "lcq_syslog"]
    for client, send in zip(received, sent[2:4], strict=True):
        assert (client["pc"], client["stages"], client["stores"]) == (0x1C32F5C, [1], 2)
        assert client["before"] == send["after"] != client["after"]
        assert client["physical"] == send["physical"] and client["source"] == send["source"]
        assert client["view"] != send["view"]
        assert index(send) < index(client)
    return received


def check(previous, runs):
    assert [run["sample"] for run in runs] == [1, 0]
    for run in runs:
        check_branch(previous, run["events"], run["sample"])
    compare_inputs(runs)


def compare_inputs(runs: Rows) -> None:
    """Limit divergence to the conditional call, returned registers and extra page.

    Args:
        runs: Matched high and low CHIF cases in execution order.
    """
    high, low = [run["events"] for run in runs]
    pos = next(i for i, r in enumerate(low) if r["event"] == "CHIF register read")
    assert high[:pos] == low[:pos] and len(high) == len(low) + 1
    # Only the read, conditional call, return registers and mapped page count differ.
    assert high[pos + 1]["pc"] == 0x2D0A4 and high[pos + 1]["lr"] == 0x2D0A0
    assert high[pos + 2] == dict(low[pos + 1], r0=1, lr=0x2D0A0)
    assert high[pos + 3:pos + 5] == low[pos + 2:pos + 4]
    switch = low[pos + 4]
    assert switch["event"] == SWITCH and switch["pages"] == 17
    assert high[pos + 5] == dict(switch, pages=18)
    assert high[pos + 6:] == low[pos + 5:]


def controls(previous, runs):
    # Change the same field in both branches. Branch equality alone cannot catch these.
    changes = (
        ("HEALTH SMIF retry instruction", "returns", []),
        ("runtime lookup result read", "local", 0),
        ("HEALTH SMIF timer pending", "deadline", 0),
        ("HEALTH SMIF timer elapsed", "counter", 1),
        ("log queue publish", "stages", []),
        ("log queue consume", "before", "wrong"),
        ("log client yielded", "handle", 92),
        ("aliased semaphore wait", "handle", 5),
        ("json_dsp FYI binding retained", "status", 0),
        ("modeled peer board read", "value", 1),
        ("CHIF register read", "physical", 0),
        ("CHIF shared buffer cleared", "length", 8192),
        ("CHIF shared buffer cleared", "device_pages", 4095),
        ("CHIF device store pending", "value", 0x27FE0000),
    )
    for label, key, value in changes:
        changed = []
        for run in runs:
            rows = run["events"].copy()
            i = next(i for i, r in enumerate(rows) if r["event"] == label)
            assert rows[i][key] != value
            rows[i] = dict(rows[i], **{key: value})
            changed.append(dict(run, events=rows))
        try:
            check(previous, changed)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted changed {label} field {key}")
    return len(changes)


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    previous = load_rows(SNTP)
    archive = load_rows(EXPECTED)
    actual = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else archive
    check(previous, actual)
    count = controls(previous, actual)
    assert actual == archive
    print(f"Verified both CHIF inputs through the pending device write, "
          f"{sum(len(run['events']) for run in actual)} events and {count} negative controls.")
