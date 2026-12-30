"""Compare two cold service-discovery schedules over five simulated seconds."""

import json
from functools import lru_cache
from pathlib import Path
import sys

import check_eeprom_cycles as polls
import check_eeprom_frames as frames
import check_peci_domains_trace as domains
import check_service_chain as chain
import check_volume_fan as startup
import check_volume_i2c as i2c
import check_volume_retry as retry
from check_thermal_workers_trace import RESUME, SWITCH, Rows, load_rows, matching, ordered, single

read_prior = lru_cache(maxsize=8)(load_rows)
EXPECTED = i2c.EXPECTED.with_name("volume-discovery.ndjson.gz")
STAGES = ("VOLUME_REQUEUE", "VOLUME_CYCLES", "VOLUME_DISCOVERY")
DIRECTORY = "fan discovery directory"
BACKLOG = "BLACKBOX queued behind VRD"
GPIO = "modeled GPIO sample"
STORE = "discarded GPIO store"
OUTPUT = "HEALTH fan output or release site"
DURATION = 5 << 32


def recording(path: Path) -> list[Rows]:
    """Extract the continuation and verify the incoming populated handoff.

    Args:
        path: Raw output of one fresh run.

    Returns:
        The requeue, next cycle and observation window.
    """
    reports = {}
    stages = ("FAN_RETRY", "VOLUME_I2C", *STAGES)
    with path.open() as stream:
        for line in stream:
            name, _, payload = line.partition(" ")
            if name in stages:
                assert name not in reports
                reports[name] = json.loads(payload)
    assert tuple(reports) == stages
    assert reports["FAN_RETRY"] == read_prior(retry.EXPECTED)
    assert reports["VOLUME_I2C"] == read_prior(i2c.EXPECTED)
    return [reports[key] for key in STAGES]


def compare_logs(zero: Path, indexed: Path) -> Rows:
    """Keep the shared prefix once and require both cold executions to agree.

    Args:
        zero: Cold run retaining zero reads.
        indexed: Cold run supplying high-byte indices after BLACKBOX queues.

    Returns:
        Four reports in canonical archive order.
    """
    requeue, cycles, control = recording(zero)
    other, repeated, tagged = recording(indexed)
    assert requeue == other and cycles == repeated
    return [dict(stage=key, events=rows) for key, rows in (
        (STAGES[0], requeue), (STAGES[1], cycles), ("zero", control), ("indexed", tagged))]


def check_directory(snapshot: dict, initial: Rows, pair: dict) -> None:
    """Anchor three observed names to their earlier resolved endpoints.

    Args:
        snapshot: First directory observation.
        initial: I²C trace preceding the comparison.
        pair: Observed I²C queue.
    """
    services = snapshot["services"]
    known = ("GpioService", "I2CService", "iLOEvents")
    missing = ("iLOService", "hostService", "pwrmgr_api")
    assert set(services) == set(known + missing)
    assert all(services[key] is None for key in missing)
    assert len({services[key]["slot"] for key in known}) == 3
    for key in known:
        entry = services[key]
        assert 0 <= entry["slot"] < 1024 and entry["kind"] & 63 == 3
    gpio = single(initial, chain.LOOKUP, name=known[0], handle=207, response_word=0)
    assert services[known[0]]["endpoint"] == gpio["target"]
    rtc = single(read_prior(startup.first.EXPECTED), "RTC worker queued before idle", handle=94)
    assert services[known[1]]["endpoint"] == rtc["endpoint"]
    assert services[known[1]]["peer"] == rtc["server"] == pair["server"]
    smif = read_prior(startup.first.SMIF)[-1]["events"]
    event = single(smif, "client bound to queued provider receive", name=known[2], handle=87)
    assert services[known[2]]["endpoint"] == event["endpoint"]
    assert services[known[2]]["peer"] == event["server"]


def check_poll(rows: Rows, pair: dict, start: dict, count: int, timer: int, launch: dict) -> None:
    """Follow the clock and EEPROM transactions through one more queued attempt.

    Args:
        rows: Events since the previous queue boundary, ending on requeue.
        pair: Original I²C pair and waiting clock request.
        start: Prior messaging task boundary.
        count: Attempt counter before the delay.
        timer: Timer observed on the first populated poll.
        launch: Original messaging task registration.
    """
    queue = dict(client=pair["client"], worker=pair["worker"], rtc=pair["waiting"],
                 server=pair["server"], rx=pair["rx"], request=pair["tx"], tx=pair["queued"])
    polls.check_cycle(rows, queue, start, count, timer_handle=timer)
    saved = matching(rows, polls.FRAME)
    assert len(saved) == 2
    for frame, poll in zip(saved, matching(rows, polls.POLL), strict=True):
        assert frame["task"] == poll["task"] == launch["child"]
        assert (frame["pc"], frame["count"]) == (poll["pc"], poll["count"])
        assert launch["bottom"] <= frame["sp"] < launch["sp"]
        frames.check_stack(frame["frames"], launch["sp"], frame["sp"], False)


def check_period(rows: Rows, first: Rows, parent: int, count: int, upstream: int) -> None:
    """Bind each retry to its caller, wait and last delivered clock sample.

    Args:
        rows: One interval of native work.
        first: Fan rearm trace on the populated schedule.
        parent: Initial HEALTH task.
        count: Expected attempts by each HEALTH task.
        upstream: Expected attempts by each service publisher's parent.
    """
    fan = first[-2]["task"]
    clients = ((parent, 66, count), (fan, 407, count), (0x23990000, 47, upstream),
               (0x2361E000, 47, upstream))
    for task, handle, expected in clients:
        chain.check_repeated(rows, first, task, expected)
        times = []
        now = None
        for row in rows:
            if row["event"] == retry.TICK:
                now = row["now"]
            if row.get("task") != task:
                continue
            if row["event"] == chain.LOOKUP:
                assert len(times) % 2 == 0 and now is not None
                if times:
                    assert polls.DELAY <= now - times[-1] < polls.DELAY + (1 << 32) // 1000
                times.append(now)
            elif row["event"] in (polls.WAIT, polls.BLOCK):
                assert len(times) % 2 == 1 and now is not None
                assert row["handle"] == handle and row["remaining_q32"] == polls.DELAY
                times.append(now)
        assert len(times) == 2 * expected
    assert not matching(rows, OUTPUT)


def check_time(rows: Rows, previous: dict) -> None:
    """Enforce the same deadline and first crossing under independent idle grids.

    Args:
        rows: One complete comparison window.
        previous: Last idle delivery on the shared prefix.
    """
    now, counter = previous["now"], previous["counter"]
    deadline = now + DURATION
    for i, row in enumerate(rows):
        if row["event"] == retry.SAMPLE:
            assert row["base"] == counter and row["delay"] == 1000
            assert rows[i + 1]["event"] == retry.TICK and rows[i + 1]["counter"] == row["counter"]
        if row["event"] == retry.TICK:
            delay = rows[i - 1]["delay"] if rows[i - 1]["event"] == retry.SAMPLE else 1
            assert now < deadline and row["counter"] == counter + delay
            assert abs((row["now"] - now) * 1000000 - (delay << 32)) < 2000000
            now, counter = row["now"], row["counter"]
    assert deadline <= now < deadline + (1 << 32) // 1000
    assert rows[-5]["now"] == now and rows[-1]["counter"] == counter


def check_gpio(control: Rows, tagged: Rows, cycles: Rows, directory: dict) -> None:
    """Verify the first divergence and replies to the three original GPIO clients.

    Args:
        control: Repeated zero reads.
        tagged: Indexed input after the queue observation.
        cycles: Preceding activity with the direct VRD send.
        directory: Earlier directory sample containing the GPIO endpoint.
    """
    paired = single(cycles, polls.COPY, task=0x22601000, worker=0x23240000, length=12)
    worker = paired["worker"]
    direct = single(cycles, SWITCH, task=paired["task"], handle=135, operation=152, next_task=worker)
    ordered(cycles, paired, direct)
    link = directory["services"]["GpioService"]
    queue = single(control, BACKLOG, task=0x24BFE000, tx=paired["tx"], rx=paired["rx"],
                   endpoint=link["endpoint"], server=link["peer"])
    assert queue == single(tagged, BACKLOG)
    message, blackbox = queue["clients"]
    assert message[:2] == [25, 0x240A0000] and blackbox == [34, queue["task"], queue["request"]]
    assert len({paired["tx"], message[2], blackbox[2]}) == 3
    mismatch = next(i for i, (left, right) in enumerate(zip(control, tagged)) if left != right)
    assert control.index(queue) < mismatch
    read = control[mismatch]
    assert read == dict(event=GPIO, task=worker, pc=0x10A78, offset=184, width=2, value=0)
    assert tagged[mismatch] == dict(read, value=256)
    for rows, indexed in ((control, False), (tagged, True)):
        traffic = [r for r in matching(rows, polls.COPY) if worker in (r["task"], r["worker"])]
        groups = []
        for i, row in enumerate(rows):
            if row["event"] not in (STORE, GPIO) or row["offset"] != 184:
                continue
            assert row["task"] == worker and row["width"] == 2
            if row["event"] == STORE:
                assert row["value"] == 0
                groups.append([])
            else:
                assert row["pc"] == 0x10A78
                expected = len(groups[-1]) << 8 if indexed and i >= mismatch else 0
                assert row["value"] == expected
                groups[-1].append(row["value"])
        if not indexed:
            assert not traffic and groups and all(group == [0, 0] for group in groups)
            continue
        assert len(traffic) == 25 and len(groups) > 1
        expected = [(worker, paired["task"], paired["rx"], paired["tx"], 515)]
        for _, client, record in (blackbox, message):
            expected.extend(((client, worker, record, paired["rx"], 12),
                             (worker, client, paired["rx"], record, 515)))
        assert [(r["task"], r["worker"], r["tx"], r["rx"], r["length"]) for r in traffic[:5]] == expected
        ordered(rows, single(rows, BACKLOG), rows[mismatch], *traffic)


def check(reports: Rows) -> list[tuple[int, int, int]]:
    """Check directory state, per-task attempts and GPIO behavior across both schedules.

    Args:
        reports: Common prefix and the two continuations in archive order.

    Returns:
        Poll interval breakdowns for attempts seven and six in simulated Q32 ticks.
    """
    assert [r["stage"] for r in reports] == [*STAGES[:2], "zero", "indexed"]
    requeue, cycles, control, tagged = (r["events"] for r in reports)
    initial = read_prior(i2c.EXPECTED)
    first = read_prior(retry.EXPECTED)
    pair = first[-1]
    launch = frames.dispatch(read_prior(frames.TASKS))
    assert launch["child"] == pair["client"]
    observed = requeue[0]
    assert observed["event"] == DIRECTORY and observed["stage"] == "eight"
    assert observed["now"] == initial[-5]["now"]
    check_directory(observed, initial, pair)
    assert requeue[1]["event"] == RESUME and requeue[1]["task"] == initial[-7]["next_task"]
    assert requeue[1]["entry"] == initial[-7]["pc"]
    delay = initial[-6]
    poll = single(requeue, polls.POLL, task=pair["client"], count=7, pc=0x175EC, r0=2)
    submit = single(requeue, polls.RETRYING, task=pair["client"], request=pair["tx"])
    boundary = single(requeue, polls.BOUNDARY, owner=initial[-5]["fan"], state=21)
    ordered(requeue, poll, submit, boundary)
    assert requeue[-2] is boundary and delay["remaining_q32"] <= boundary["now"] - observed["now"] < 6 * (1 << 32) // 1000
    assert requeue[-1] == dict(observed, stage="seven", now=boundary["now"])
    assert cycles[-1] == dict(observed, stage="six", now=cycles[-2]["now"])
    previous = matching(cycles, retry.TICK)[-1]
    assert previous["now"] == cycles[-1]["now"]
    check_poll(cycles[:-1], pair, boundary, 7, delay["handle"], launch)
    intervals = [chain.poll_intervals(cycles[:-1], boundary, pair["worker"])]
    parent = matching(first, polls.WAIT, handle=66)[0]["task"]
    check_period(cycles, first, parent, 25, 24)
    cpu = single(read_prior(startup.EXPECTED)[0]["events"], "CPU ready")
    for rows in (control, tagged):
        check_time(rows, previous)
        check_period(rows, first, parent, 40, 40)
        polls_done = matching(rows, polls.BOUNDARY)
        assert len(polls_done) == 2
        end = rows.index(polls_done[-1]) + 1
        check_poll(rows[:end], pair, cycles[-2], 6, delay["handle"], launch)
        intervals.append(chain.poll_intervals(rows[:end], cycles[-2], pair["worker"]))
        sleeps = matching(rows, "HEALTH worker sleep", task=cpu["child"])
        assert len(sleeps) == 5
        for sleep in sleeps:
            assert sleep["name"] == cpu["name"] and sleep["delay_us"] == 1000000
            assert (sleep["seconds"], sleep["fraction"]) == (1, 0)
            assert cpu["stack"][0] <= sleep["argument"] < cpu["stack"][1]
        assert rows[-5] == dict(observed, stage="finish", now=matching(rows, retry.TICK)[-1]["now"])
        assert rows[-4:-1] == initial[-4:-1]
        assert rows[-1] == dict(initial[-1], counter=matching(rows, retry.TICK)[-1]["counter"])
    check_gpio(control, tagged, cycles, observed)
    return intervals


def controls(reports: Rows) -> int:
    """Require invalid observations to fail semantic checks before archive comparison.

    Args:
        reports: Already validated continuation.

    Returns:
        Number of rejected mutations.
    """
    changes = [
        (0, polls.POLL, "count", {}), (0, polls.RETRYING, "request", {}),
        (1, polls.ACK, "tx", {}), (1, polls.RETURN, "status_word", {}),
        (1, polls.FRAME, "sp", {}), (1, DIRECTORY, "now", {}),
        (1, chain.LOOKUP, "descriptor", {"partition": 20, "name": "hostService"}),
        (2, chain.STACK, "result", {"task": 0x229EE000}), (2, retry.TICK, "counter", {}),
        (2, BACKLOG, "request", {}), (2, GPIO, "value", {"offset": 184}),
        (2, polls.POLL, "r0", {}), (2, "HEALTH worker sleep", "fraction", {}),
        (3, chain.LOOKUP, "response_word", {"partition": 17, "name": "iLOService"}),
        (3, BACKLOG, "tx", {}), (3, GPIO, "value", {"offset": 184, "value": 256}),
        (3, polls.COPY, "rx", {"worker": 0x22601000, "length": 515}),
        (3, startup.LOCK, "owner", {"handle": 87}), (3, startup.TABLE, "counter", {}),
    ]
    for stage, event, key, filters in changes:
        rows = reports[stage]["events"]
        row = matching(rows, event, **filters)[0]
        row[key] ^= 1
        try:
            check(reports)
        except AssertionError:
            continue
        finally:
            row[key] ^= 1
        raise AssertionError((stage, event, key))
    return len(changes)


def main(paths: list[str]) -> None:
    """Validate archived observations or compare both fresh runs to the recording.

    Args:
        paths: Zero and indexed log paths, or no paths for an archived check.
    """
    assert __debug__ and len(paths) in (0, 2)
    expected = read_prior(EXPECTED)
    reports = compare_logs(Path(paths[0]), Path(paths[1])) if paths else expected
    intervals = check(reports)
    handoffs = ((18, 8), (4569, 1223), (7588, 2004), (7508, 1985))
    for i, (report, (starts, switches)) in enumerate(zip(reports, handoffs, strict=True)):
        turns = report["events"]
        if i == 0:
            domains.dispatches(turns[1:], read_prior(i2c.EXPECTED)[-7], starts_count=starts, switches=switches)
        else:
            assert (turns[0]["task"], turns[0]["entry"]) == (0x2264B000, 0x1780A28)
            domains.dispatches(turns, None, starts_count=starts, switches=switches)
    rejected = controls(reports)
    assert reports == expected
    for label, times in zip(("seven", "six zero", "six indexed"), intervals, strict=True):
        print(label, "queue, device and retry milliseconds", *(round(t * 1000 / (1 << 32), 3) for t in times))
    print("Matched discovery reports", [len(r["events"]) for r in reports], "and rejected", rejected, "mutations.")


if __name__ == "__main__":
    main(sys.argv[1:])
