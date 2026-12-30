"""HEALTH reads GPIO before it creates its PECI tasks and waits on the device.

The populated replay has its own clock and pending clients. Reuse transfer
checks only where the actual participants and command layouts agree.
"""

from copy import deepcopy
import json
from pathlib import Path
import sys

import check_gpio_index_trace as index
import check_gpio_peer_trace as peer
import check_gpio_reply_trace as reply
import check_gpio_scan_trace as scan
import check_gpio_second_trace as second
import check_peci_clients_trace as clients
import check_peci_start_trace as start
import check_peci_wait_trace as wait
from check_volume_interface import CHANNEL, EXPECTED as INTERFACE, HEALTH, SAMPLE, Rows, load_rows, matching, single
from check_volume_smif import redact_xeplat

EXPECTED = INTERFACE.with_name("volume-peci.ndjson.gz")
# Reports are printed at different times in the forked process. Retain
# both comparisons separately from the continuing zero-byte schedule.
REPORTS = ("GPIO_QUEUE", "GPIO_INDEX", "GPIO_REPLY", "GPIO_PEER", "GPIO_SECOND",
           "GPIO_SCAN", "PECI_START", "PECI_CLIENTS", "PECI_WAIT")
CLOCK = "idle clock delivery"
GRID = "modeled idle sample"


def recording(path: Path) -> Rows:
    """Validate platform bytes in memory before reducing them to counts.

    Args:
        path: Raw runner output, local to this replay.

    Returns:
        One stage per report with alternate samples grouped together.
    """
    reports: dict[str, Rows] = {key: [] for key in REPORTS}
    with path.open() as stream:
        for line in stream:
            tag, _, data = line.partition(" ")
            if tag in reports:
                reports[tag].append(json.loads(data))
    assert [len(r) for r in reports.values()] == [1, 2, 3, 1, 1, 1, 1, 1, 1]
    rows = [values if len(values) > 1 else values[0] for values in reports.values()]
    device = rows[-1][:-1]
    wait.check(device, rows[-2], rows[-3])
    name = single(device, wait.NAME)
    name["payload_bytes"] = len(bytes.fromhex(name.pop("payload")))
    for stage in (rows[0], *rows[3:]):
        redact_xeplat(stage)
    return [dict(stage=key, events=value) for key, value in zip(REPORTS, rows, strict=True)]


def check_wake(previous: Rows, rows: Rows, branches: Rows) -> None:
    """Connect the GPIO timer, clock deliveries and final native switch.

    Args:
        previous: Parent submission, paired request and released table.
        rows: Scheduled turns through the selection of the GPIO worker.
        branches: Zero and indexed executions after selection.
    """
    request, pair, sample = previous[-3:]
    assert rows[0]["task"] == previous[-4]["next_task"]
    assert not matching(rows, reply.RESUME, task=pair["worker"])
    assert not matching(rows, reply.RESUME, task=HEALTH)
    assert not matching(rows, "BLACKBOX GPIO request queued")
    grid = matching(rows, GRID)
    deliveries = matching(rows, CLOCK)
    assert len(grid) == 37 and len(deliveries) == 46
    # The Q32 clock and microsecond counter were observed together at
    # the final SMIF wake. No clock delivery intervenes before submission.
    anchor = single(load_rows(CHANNEL)[1]["events"], "HEALTH SMIF timer elapsed", task=HEALTH, attempt=4)
    assert anchor["counter"] == sample["counter"]
    deadline = anchor["now"] + pair["remaining_q32"]
    times = [row["counter"] for row in deliveries]
    assert sample["counter"] <= times[0] and times == sorted(times)
    assert all(row["now"] < deadline for row in deliveries[:-1])
    assert 0 <= deliveries[-1]["now"] - deadline < 4295
    current = None
    selected = previous[-4]["next_task"], previous[-4]["pc"]
    counter, now = anchor["counter"], anchor["now"]
    for i, row in enumerate(rows):
        if row["event"] == reply.RESUME:
            assert current is None
            if selected is not None:
                assert selected == (row["task"], row["entry"])
            current = row["task"]
            selected = None
        elif row["event"] == reply.SWITCH:
            assert row["task"] == current
            current = None
            selected = row["next_task"], row["pc"]
        elif row["event"] == GRID:
            assert row["base"] == counter and row["task"] == current
            assert row["delay"] == min(1000, ((deadline - now) * 1000000 + (1 << 32) - 1) >> 32)
            assert row["health_deadline"] == deadline
            delivery = rows[i + 1]
            assert delivery["event"] == CLOCK and delivery["counter"] == row["counter"]
            assert delivery["handle"] == 55 and delivery["operation"] == 153
        elif row["event"] == CLOCK:
            assert row["task"] == current
            current = None
            # Idle clock delivery does not name the next task.
            step = rows[i - 1]["delay"] if rows[i - 1]["event"] == GRID else 1
            counter += step
            assert row["counter"] == counter
            now = row["now"]
            elapsed = ((counter - anchor["counter"]) << 32) // 1000000
            assert now - anchor["now"] - elapsed in (0, 1)
    assert current is None and selected is not None
    switch, timer = rows[-2:]
    assert switch["event"] == reply.SWITCH and switch["next_task"] == pair["worker"]
    assert (switch["partition"], switch["operation"], switch["handle"], switch["state"]) == (6, 153, 55, 21)
    assert timer["event"] == index.WAIT and timer["task"] == switch["task"]
    assert timer["handle"] == 55 and timer["remaining_q32"] == 4294
    assert request["members"] == pair["members"]
    for branch in branches:
        assert branch["wake"] == switch and branch["turn"][0]["entry"] == switch["pc"]
    zero = branches[0]["turn"]
    assert [r["event"] for r in zero] == [
        reply.RESUME, index.POLL, index.SUPERVISOR, "timer blocked into idle", CLOCK]
    blocked, tick = zero[-2:]
    assert blocked["task"] == tick["task"] == pair["worker"]
    assert blocked["record"] == pair["timer"] and blocked["handle"] == tick["handle"] == 47
    assert blocked["deadline"] - deliveries[-1]["now"] == blocked["remaining_q32"] == 214748364
    assert tick["operation"] == 153 and tick["counter"] == times[-1] + 1
    assert tick["deadline"] <= tick["now"] < blocked["deadline"]
    index.check_turns(branches, pair)


def check(previous: Rows, cases: Rows) -> None:
    """Verify each stage against the retained state from its own caller.

    Args:
        previous: Recorded populated interface startup.
        cases: Normalized GPIO comparisons and the continuing PECI execution.
    """
    assert [case["stage"] for case in cases] == list(REPORTS)
    queue, branches, samples, registration, response, reads, driver, calls, device = [
        case["events"] for case in cases]
    check_wake(previous, queue, branches)
    reply.check_transfers(samples, previous[-2], previous[-3], [20, 20, 49, 8, 25, 8], registration[0]["task"])
    initial, service = matching(registration, reply.RESUME)
    assert initial["partition"] == 34 and initial["entry"] == samples[-1]["events"][-1]["pc"]
    scheduled = single(registration, "cold startup peer scheduled", name="pmci_service_task")
    switch = single(registration, reply.SWITCH, task=initial["task"], operation=56)
    assert scheduled["task"] == switch["next_task"] == service["task"]
    assert scheduled["entry"] == switch["pc"] == service["entry"]
    peer.check_registration(registration[registration.index(service):])
    binding = single(queue, "provider binding resolved by endpoint", name="iLOEvents")
    second.check_pmci(response, registration, binding=binding)
    second.check_reply(response, samples[-1]["events"])
    clients.check_schedule(reads, response[-1]["running"], 27)
    scan.check_reads(reads, response)
    scan.check_child(reads, HEALTH)
    start.check(driver, reads[-1])
    clients.check(calls, driver)
    wait.check(device[:-1], calls, driver, lengths_only=True)
    sample = single(device, SAMPLE, task=HEALTH)
    wake = matching(queue, CLOCK)[-1]
    assert device[-1] is sample and sample["counter"] == wake["counter"]
    assert single(device, wait.WAIT)["now"] == wake["now"]
    assert sample == dict(previous[-1], stage="IODPECI wait", counter=sample["counter"])


def controls(previous: Rows, cases: Rows) -> int:
    """Corrupt a single observation and require semantic checks to reject it.

    Args:
        previous: Valid predecessor with the paired VRD request.
        cases: Unchanged comparisons and continuing schedule.

    Returns:
        Number of independently rejected changes before archive equality.
    """
    probes = (
        (0, GRID, "counter", 0), (0, GRID, "health_deadline", 0),
        (0, CLOCK, "counter", 0), (0, reply.SWITCH, "operation", 0),
        (0, index.WAIT, "remaining_q32", 0),
        (1, "timer blocked into idle", "record", 0), (1, CLOCK, "handle", 0),
        (1, index.POLL, "reads", 127), (1, index.STORE, "value", 0),
        (1, reply.COPY, "rx", 0), (2, reply.PACKET, "direct", False),
        (2, reply.BYTE, "physical", 0), (2, reply.REPLY, "sample", 1),
        (2, reply.COPY, "tx", 0), (3, peer.REGION, "owner", 0),
        (3, peer.REPLY, "response_word", 138),
        (4, "provider binding resolved by endpoint", "endpoint", 0),
        (4, second.TRANSFER, "count", 0), (4, second.AVAILABLE, "request", 0),
        (5, scan.READ, "index", 0), (5, reply.BYTE, "physical", 0),
        (5, reply.COPY, "rx", 0), (5, scan.ACTIVATED, "state", 4),
        (6, start.ENTER, "pc", 0), (6, start.STORE, "width", 2),
        (7, clients.PAIRED, "caller", 0), (7, clients.QUEUED, "endpoint", 0),
        (8, wait.RECEIVED, "payload_bytes", 0), (8, wait.REPLIED, "reply_bytes", 0),
        (8, wait.WRITE, "physical", 0), (8, wait.WAIT, "deadline", 0),
        (8, wait.WAIT, "node", 0), (8, SAMPLE, "table", ""), (8, SAMPLE, "registers", []),
    )
    for stage, event, key, replacement in probes:
        changed = cases.copy()
        changed[stage] = deepcopy(cases[stage])
        rows = changed[stage]["events"]
        if stage == 1:
            branch = 0 if event in ("timer blocked into idle", CLOCK) else 1
            rows = rows[branch]["turn"]
        elif stage == 2:
            rows = rows[0]["events"]
        row = matching(rows, event)[-1]
        assert row[key] != replacement
        row[key] = replacement
        try:
            check(previous, changed)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} {key}")
    return len(probes)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    predecessor = load_rows(INTERFACE)
    expected = load_rows(EXPECTED)
    actual = recording(Path(sys.argv[1])) if len(sys.argv) == 2 else expected
    check(predecessor, actual)
    count = controls(predecessor, actual)
    assert actual == expected
    print(f"Verified populated HEALTH through the IODPECI wait and rejected {count} mutations.")
