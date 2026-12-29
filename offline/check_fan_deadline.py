"""Measure simulated time to the pending fan retry across contiguous saved checkpoints."""

from check_thermal_workers_trace import Rows, load_rows, matching, single
from check_provider_config import EXPECTED

FAN = 0x229EE000
TIMER = 407
PATH = ("eeprom-return", "eeprom-sync", "ilo-call", "ilo-endpoint", "ilo-client", "host-service",
        "host-monitors", "perstat", "media-boot-clear", "second-log", "provider-config", "board-wait", "ip-return",
        "power-host", "host-replies", "power-gpio", "uhci-power", "power-delay", "usb-listener", "usb-keyboard")


def pending_wait(through: str = PATH[-1]) -> tuple[dict, Rows]:
    rows = load_rows(EXPECTED.with_name(PATH[0] + ".ndjson.gz"))
    arm = matching(rows, "timer blocked into idle", task=FAN, partition=8, handle=TIMER)[-1]
    index = next(i for i, row in enumerate(rows) if row is arm)
    lookup, posted = rows[index-2:index]
    assert lookup["event"] == "HEALTH service lookup result" and lookup["task"] == FAN
    assert (lookup["name"], lookup["result"]) == ("pwrmgr_api", 138)
    assert (posted["operation"], posted["handle"], posted["status"]) == (70, TIMER, 0)
    later = rows[index+1:]
    for name in PATH[1:PATH.index(through) + 1]:
        later.extend(load_rows(EXPECTED.with_name(name + ".ndjson.gz")))
    return arm, later


def remaining(arm: dict, later: Rows) -> int:
    assert arm["remaining_q32"] == 1 << 29
    now = arm["deadline"] - arm["remaining_q32"]
    first = later[0]
    assert (first["event"], first["task"], first["handle"]) == ("idle clock delivery", FAN, TIMER)
    for row in later:
        assert row.get("next_task") != FAN and row.get("selected") != FAN
        assert row is first or row.get("task") != FAN
        if row["event"] == "idle clock delivery":
            assert now <= row["now"] < arm["deadline"]
            now = row["now"]
    return arm["deadline"] - now


def rearmed_wait(arm: dict, earlier: Rows, rows: Rows) -> tuple[dict, int]:
    """Follow the old deadline through dispatch, the failed lookup and the next wait."""
    now = arm["deadline"] - remaining(arm, earlier)
    clock = "idle clock delivery"
    selected = matching(rows, "native task switch", next_task=FAN)
    assert len(selected) == 2 and selected[0]["pc"] == arm["resume"]
    first = rows.index(selected[0])
    assert all(r.get("task") != FAN and r.get("selected") != FAN for r in rows[:first])
    clocks = matching(rows[:first], clock)
    for sample in clocks[:-1]:
        assert now <= sample["now"] < arm["deadline"]
        now = sample["now"]
    wake = clocks[-1]["now"]
    assert arm["deadline"] <= wake and wake - arm["deadline"] == 188978
    for switch in selected:
        index = rows.index(switch)
        resumed = next(r for r in rows[index + 1:] if r["event"] == "partition resumed with verified initial mapping")
        assert resumed["task"] == FAN and resumed["entry"] == switch["pc"]
    lookup = matching(rows, "runtime resource lookup reply", task=FAN, name="pwrmgr_api")
    assert len(lookup) == 1 and lookup[0]["response_word"] == 138
    waits = matching(rows, "native peer timer wait", task=FAN, handle=TIMER)
    assert len(waits) == 1
    wait = waits[0]
    index = rows.index(wait)
    result, posted, switch = rows[index - 3:index]
    assert first < rows.index(lookup[0]) < rows.index(selected[1]) < index - 3
    assert result["event"] == "HEALTH service lookup result" and result["task"] == FAN
    assert result["name"] == "pwrmgr_api" and result["result"] == 138
    assert posted["event"] == "initial task supervisor reply" and posted["partition"] == 8
    assert (posted["handle"], posted["operation"], posted["status"]) == (TIMER, 70, 0)
    assert switch["event"] == "native task switch" and switch["task"] == FAN
    assert (switch["handle"], switch["operation"], switch["state"]) == (TIMER, 153, 21)
    assert not matching(rows[first:index], clock)
    assert wait["record"] == arm["record"] and wait["now"] == wake
    assert wait["deadline"] - wake == wait["remaining_q32"] == 1 << 29
    now = wake
    for row in rows[index + 1:]:
        assert FAN not in (row.get("next_task"), row.get("selected"), row.get("task"))
        if row["event"] in (clock, "modeled yield clock delivery"):
            if row["event"] != clock:
                assert now == row["before"] < row["deadline"] <= row["now"]
            assert now <= row["now"] < wait["deadline"]
            now = row["now"]
    return wait, wait["deadline"] - now


def busy_retry(rows: Rows, timer: dict, now: int) -> dict:
    """Follow a particular live timer through expiry, two selections and rearming."""
    samples = matching(rows, "modeled runnable clock sample")
    assert len(samples) == 26
    counter = 69458582
    for sample in samples:
        assert (sample["timer"], sample["target"]) == (timer["record"], timer["deadline"])
        assert sample["mode"] == "grid" and sample["queued"] == 0x200EF360
        assert sample["before"] == now < timer["deadline"]
        remaining = timer["deadline"] - now
        step = min(1000, (remaining * 1000000 + (1 << 32) - 1) >> 32)
        assert (sample["base"], sample["counter"]) == (counter, counter + step)
        counter += step
        now = sample["now"]
    assert now - timer["deadline"] == 4295
    first, second = matching(rows, "native task switch", next_task=FAN)
    assert first["task"] == 0x2264B000 and second["task"] == 0x234B9000
    assert rows.index(first) > rows.index(samples[-1])
    assert not any(FAN in (r.get("task"), r.get("selected")) for r in rows[:rows.index(first)])
    lookup = single(rows, "runtime resource lookup reply", task=FAN, name="pwrmgr_api", response_word=138)
    assert rows.index(first) < rows.index(lookup) < rows.index(second) < len(rows) - 4
    result, post, switch, wait = rows[-4:]
    assert result == single(rows, "HEALTH service lookup result", task=FAN, name="pwrmgr_api", result=138)
    assert post["event"] == "initial task supervisor reply" and post["partition"] == 8
    assert (post["operation"], post["handle"], post["status"]) == (70, 407, 0)
    assert switch == single(rows, "native task switch", task=FAN, handle=407, operation=153, state=21)
    assert wait == single(rows, "native peer timer wait", task=FAN, handle=407, record=timer["record"])
    assert wait["now"] == now and wait["deadline"] - now == wait["remaining_q32"] == 1 << 29
    return wait


def after_retry(rows: Rows, wait: dict) -> int:
    """Count only USB callbacks after the previous fan rearm."""
    now = wait["now"]
    counter = 69484562
    samples = matching(rows, "modeled runnable clock sample")
    assert len(samples) == 37
    for row in rows:
        assert FAN not in (row.get("task"), row.get("next_task"), row.get("selected"))
        assert row["event"] not in ("idle clock delivery", "modeled yield clock delivery")
        if row["event"] != "modeled runnable clock sample":
            continue
        assert row["task"] == 0x234B9000 and row["mode"] == "grid" and row["queued"] == 0x200EF360
        assert row["target"] == wait["deadline"] and row["timer"] == wait["record"]
        assert row["base"] == counter and row["counter"] == counter + 1000
        assert row["before"] == now and row["deadline"] == now + 4294
        assert row["now"] - now in (4294967, 4294968) and row["now"] < wait["deadline"]
        counter, now = row["counter"], row["now"]
    return now


def engine_time(rows: Rows, timer: dict, now: int, interval: int, *, buffer: bool = False) -> int:
    """Count engine callbacks and the subsequent handoff to a runnable peer."""
    assert interval in (500, 1000)
    if buffer:
        return runnable_time(rows, timer, now, interval, 69548562, 5, [11] * 15)
    return runnable_time(rows, timer, now, interval, 69521562, 27, [])


def beacon_time(rows: Rows, timer: dict, now: int) -> int:
    """The eighth callback precedes operation 90 rather than the usual operation 69."""
    return runnable_time(rows, timer, now, 1000, 69568562, 0, [11] * 6 + [5, 5, 20] + [11] * 4)


def runnable_time(rows: Rows, timer: dict, now: int, interval: int, counter: int,
                  engine_samples: int, peer_indices: list[int]) -> int:
    """Require each scheduled sample to lead to one poller wait before another sample."""
    samples = polls = 0
    for index, row in enumerate(rows):
        assert FAN not in (row.get("task"), row.get("selected"), row.get("next_task"))
        assert row["event"] not in ("idle clock delivery", "modeled yield clock delivery")
        if row["event"] == "modeled runnable clock sample":
            assert samples == polls
            if samples >= engine_samples:
                assert samples - engine_samples < len(peer_indices)
                assert row["task"] == 0x25753000
                call, switch = rows[index+1:index+3]
                assert call["event"] == "peer reached supervisor call" and call["task"] == row["task"]
                expected = (182, 90) if counter == 69575562 else (6, 69)
                assert (call["handle"], call["operation"]) == (switch["handle"], switch["operation"]) == expected
                assert switch["event"] == "native task switch" and switch["task"] == row["task"]
                assert switch["state"] == 0 and switch["next_task"] == 0x2264B000
                assert call["budget"] == 40000000 and call["index"] == peer_indices[samples - engine_samples]
            else:
                assert rows[index-1]["task"] == row["task"] == 0x2247C000
                assert rows[index-1]["entry"] == row["pc"] == 0x1780A28
            assert row["mode"] == "grid" and row["queued"] == 0x200EF360
            assert (row["timer"], row["target"]) == (timer["record"], timer["deadline"])
            assert row["base"] == counter and row["before"] == now
            assert row["deadline"] == now + 4294 <= row["now"] < timer["deadline"]
            counter += interval
            assert row["counter"] == counter
            assert abs((row["now"] - now) * 1000000 - interval * 2**32) < 1000000
            now = row["now"]
            samples += 1
        elif row["event"] == "native peer timer wait" and row["task"] == 0x2264B000:
            assert (row["handle"], row["remaining_q32"]) == (55, 4294)
            assert rows[index-1]["task"] == row["task"] and rows[index-1]["operation"] == 153
            polls += 1
            assert polls == samples
    assert samples == polls == engine_samples + len(peer_indices)
    return now


def peer_clock(rows: Rows, timer: dict, now: int, *, counter: int, tasks: tuple[int, ...],
               alternate_calls: tuple[int, ...] = (), alternate_handle: int = 4) -> int:
    """Pair each grid sample with the next peer call and completed clock poll."""
    parent, poller = 0x22A28000, 0x2264B000
    prefixes = {0x25753000: 0x0C000000, 0x25EE1000: 0x18000000}
    count = len(tasks)
    samples = polls = 0

    for i, row in enumerate(rows):
        assert row["event"] not in ("idle clock delivery", "modeled yield clock delivery")
        if polls < count:
            assert row.get("task") not in (parent, FAN)
        if row["event"] == "modeled runnable clock sample":
            assert samples == polls < count and row["mode"] == "grid"
            assert row["task"] == tasks[samples] and row["prefix"] == prefixes[tasks[samples]]
            assert (row["timer"], row["target"]) == (timer["record"], timer["deadline"])
            assert row["base"] == counter and row["before"] == now
            assert row["queued"] == 0x200EF360 and row["deadline"] == now + 4294
            assert row["counter"] == counter + 1000
            assert abs(1000 * (row["now"] - now) - 2**32) < 1000
            assert row["now"] <= timer["deadline"]
            call, switch = rows[i+1:i+3]
            expected = (alternate_handle, 90) if samples in alternate_calls else (6, 69)
            assert call["event"] == "peer reached supervisor call" and call["budget"] == 40000000
            assert (call["handle"], call["operation"]) == (switch["handle"], switch["operation"]) == expected
            assert row["task"] == call["task"] == switch["task"]
            assert switch["event"] == "native task switch" and switch["state"] == 0 and switch["next_task"] == poller
            samples += 1
            counter, now = row["counter"], row["now"]
        elif row["event"] == "native peer timer wait" and row["task"] == poller:
            assert samples == polls + 1 and (row["handle"], row["remaining_q32"]) == (55, 4294)
            assert rows[i-1]["task"] == poller and rows[i-1]["operation"] == 153
            polls += 1
    assert polls == samples == count
    return now


def network_client_time(rows: Rows, timer: dict) -> int:
    """Keep following timer 407 across both clients without predicting future dispatches."""
    assert timer["task"] == FAN and timer["handle"] == TIMER and timer["record"] == 0x229F2840
    assert timer["deadline"] == timer["now"] + (1 << 29)
    tasks = (0x25EE1000,) * 56 + (0x25753000,) * 17
    now = peer_clock(rows, timer, timer["now"], counter=69609562, tasks=tasks)
    assert now == 556867687024 < timer["deadline"]
    assert all(FAN not in (r.get("task"), r.get("selected"), r.get("next_task")) for r in rows)
    assert rows[-2]["next_task"] == 0x24642000 and rows[-1]["task"] == 0x2264B000
    return now


def snmp_time(rows: Rows, timer: dict, now: int) -> int:
    """Follow the same fan timer while the SNMP and log workers run."""
    assert now == 556867687024 and timer["deadline"] == 557091025323
    now = peer_clock(rows, timer, now, counter=69682562, tasks=(0x25753000,) * 20,
                     alternate_calls=(18, 19), alternate_handle=182)
    assert now == 556953586370 < timer["deadline"]
    assert all(FAN not in (r.get("task"), r.get("selected"), r.get("next_task")) for r in rows)
    assert rows[-2]["next_task"] == 0x25753000 and rows[-1]["task"] == 0x2264B000
    return now


def beacon_retry(rows: Rows, timer: dict, now: int) -> dict:
    """Follow the exact expiry through both HEALTH callers and their new waits."""
    parent, peer, poller = 0x22A28000, 0x25EE1000, 0x2264B000
    tasks = (0x25753000,) * 3 + (peer,) * 25
    now = peer_clock(rows, timer, now, counter=69581562, tasks=tasks, alternate_calls=(5, 8))
    assert now == timer["deadline"]
    switches = [r for r in rows if r.get("next_task") in (parent, FAN)]
    assert [(r["task"], r["next_task"]) for r in switches] == [
        (poller, parent), (parent, FAN), (peer, parent), (parent, FAN)]
    assert rows.index(switches[0]) > rows.index(matching(rows, "modeled runnable clock sample")[-1])
    assert (switches[2]["handle"], switches[2]["operation"]) == (4, 90)
    for task, handle, start, resume in ((parent, 66, switches[0], switches[2]), (FAN, TIMER, switches[1], switches[3])):
        lookup = single(rows, "runtime resource lookup reply", task=task, name="pwrmgr_api")
        result = single(rows, "HEALTH service lookup result", task=task, name="pwrmgr_api")
        assert lookup["response_word"] == result["result"] == 138
        assert rows.index(start) < rows.index(lookup) < rows.index(resume) < rows.index(result)
        post, switch, wait = rows[rows.index(result)+1:rows.index(result)+4]
        assert post["event"] == "initial task supervisor reply" and post["partition"] == 8
        assert post["handle"] == switch["handle"] == wait["handle"] == handle
        assert (post["operation"], post["status"], switch["operation"], switch["state"]) == (70, 0, 153, 21)
        assert switch["task"] == wait["task"] == task and wait["event"] == "native peer timer wait"
        assert wait["remaining_q32"] == 1 << 29
    assert rows[-1] == wait and wait["now"] == now and wait["record"] == timer["record"]
    assert wait["deadline"] == now + wait["remaining_q32"]
    return wait


def power_remaining(rows: Rows, now: int) -> int:
    """Compare against the power task's own timer, even when a peer uses handle 47."""
    task = 0x23990000
    arm, = matching(rows, "power delay argument", task=task, handle=47)
    start = rows.index(arm)
    posted, switch, wait = rows[start+1:start+4]
    assert (posted["partition"], posted["handle"], posted["operation"], posted["status"]) == (20, 47, 70, 0)
    assert switch["event"] == "native task switch" and switch["task"] == task
    assert (switch["partition"], switch["handle"], switch["operation"], switch["state"]) == (20, 47, 153, 21)
    assert wait["event"] == "native peer timer wait" and wait["task"] == task and wait["handle"] == 47
    assert wait["record"] == arm["record"] == 0x23858E40
    assert wait["remaining_q32"] == arm["duration"] == 0x7FFFFFFF
    assert wait["deadline"] == arm["now"] + arm["duration"]
    assert arm["now"] <= now < wait["deadline"]
    for row in rows[start+4:]:
        assert task not in (row.get("task"), row.get("selected"), row.get("next_task"))
    return wait["deadline"] - now


def power_wake(rows: Rows, timer: dict, now: int, power_deadline: int) -> tuple[dict, int]:
    """Track poll-driven expiry, a new fan wait and both power timer generations."""
    power = 0x23990000
    clocks = matching(rows, "idle clock delivery")
    assert len(clocks) == 150 and clocks[0]["now"] > now
    assert not matching(rows, "modeled runnable clock sample")
    previous = 69702562
    for sample in clocks:
        step = sample["counter"] - previous
        assert 0 < step <= 1000 and now < sample["deadline"] <= sample["now"]
        assert abs((sample["now"] - now) * 1000000 - step * 2**32) < 1000000
        previous, now = sample["counter"], sample["now"]

    def wake(task, deadline):
        index = next(i for i, r in enumerate(clocks) if r["now"] >= deadline)
        assert clocks[index - 1]["now"] < deadline
        start = rows.index(clocks[index])
        end = rows.index(clocks[index + 1]) if index + 1 < len(clocks) else len(rows)
        assert any(r.get("next_task") == task for r in rows[start:end])
        assert any(r.get("task") == task and r["event"].startswith("partition resumed") for r in rows[start:end])
        return clocks[index]["now"]

    expiry = wake(FAN, timer["deadline"])
    for task in (0x22A28000, FAN):
        found = single(rows, "runtime resource lookup reply", task=task, name="pwrmgr_api")
        consumed = single(rows, "HEALTH service lookup result", task=task, name="pwrmgr_api")
        assert found["response_word"] == consumed["result"] == 138
        assert rows.index(found) < rows.index(consumed)
    retry = single(rows, "timer blocked into idle", task=FAN, handle=TIMER)
    assert retry["record"] == timer["record"] and retry["deadline"] == expiry + (1 << 29)
    assert retry["remaining_q32"] == 1 << 29
    assert not any(FAN in (r.get("next_task"), r.get("selected")) for r in rows[rows.index(retry)+1:])
    arm = single(rows, "power delay argument", task=power)
    assert expiry < power_deadline <= wake(power, power_deadline) == arm["now"]
    short = single(rows, "timer blocked into idle", task=power, handle=47)
    assert short["record"] == arm["record"] == 0x23858E40 and arm["packet"] == 0xBEE80
    assert short["remaining_q32"] == arm["duration"] == 4294967
    assert short["deadline"] == arm["now"] + arm["duration"]
    assert wake(power, short["deadline"]) == now == 557520599363 < retry["deadline"]
    return retry, now


def through_registration(timer: dict, previous: dict, rows: Rows) -> int:
    """Follow timer 407 across monitor, API launch and publication on the same grid."""
    assert (timer["task"], timer["handle"]) == (FAN, TIMER)
    now, counter = previous["now"], previous["counter"]
    for row in rows:
        assert FAN not in (row.get("selected"), row.get("next_task"), row.get("task"))
        assert row["event"] != "modeled runnable clock sample"
        if row["event"] == "idle clock delivery":
            step = row["counter"] - counter
            assert 0 < step <= 1000 and now < row["deadline"] <= row["now"] < timer["deadline"]
            assert abs((row["now"] - now) * 1000000 - step * 2**32) < 1000000
            now, counter = row["now"], row["counter"]
    assert counter == 69838585 and now == 557537800706
    return timer["deadline"] - now


if __name__ == "__main__":
    assert __debug__
    arm, later = pending_wait()
    gap = remaining(arm, later)
    for changed in (dict(event="idle clock delivery", now=arm["deadline"]),
                    dict(event="native task switch", next_task=FAN),
                    dict(event="timer blocked into idle", task=FAN)):
        try:
            remaining(arm, [*later, changed])
        except AssertionError:
            continue
        raise AssertionError(changed)
    rows = load_rows(EXPECTED.with_name("fan-rearm.ndjson.gz"))
    extension = load_rows(EXPECTED.with_name("dvi-services.ndjson.gz"))
    extension.extend(load_rows(EXPECTED.with_name("service-post.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("task-monitor.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("media-resume.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("media-poll-wait.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("discovery.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("ers-storage.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("ers-readback.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("ers-services.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("console-start.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("console-workers.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("listener-clock.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("listener-workers.ndjson.gz")))
    extension.extend(load_rows(EXPECTED.with_name("listener-peer.ndjson.gz")))
    wait, gap = rearmed_wait(arm, later, rows + extension)
    grid = load_rows(EXPECTED.with_name("busy-grid.ndjson.gz"))
    current = busy_retry(grid, wait, wait["deadline"] - gap)
    repoll = load_rows(EXPECTED.with_name("usb-repoll.ndjson.gz"))
    engine = load_rows(EXPECTED.with_name("engine-service.ndjson.gz"))
    assert engine[0]["entry"] == repoll[-1]["resume"] and engine[0]["task"] == repoll[-1]["task"]
    assert engine[-1]["event"] == "engine directory return"
    repoll.extend(engine)
    now = after_retry(repoll, current)
    timed = load_rows(EXPECTED.with_name("engine-grid.ndjson.gz"))
    assert timed[0]["entry"] == engine[-1]["resume"] and timed[0]["task"] == engine[-1]["task"]
    now = engine_time(timed, current, now, 1000)
    buffer_rows = load_rows(EXPECTED.with_name("dvc-buffer.ndjson.gz"))
    now = engine_time(buffer_rows, current, now, 1000, buffer=True)
    beacon = load_rows(EXPECTED.with_name("beacon-start.ndjson.gz"))
    now = beacon_time(beacon, current, now)
    retry = load_rows(EXPECTED.with_name("beacon-retry.ndjson.gz"))
    current = beacon_retry(retry, current, now)
    client = load_rows(EXPECTED.with_name("network-client.ndjson.gz"))
    now = network_client_time(client, current)
    snmp = load_rows(EXPECTED.with_name("snmp-log.ndjson.gz"))
    now = snmp_time(snmp, current, now)
    print(f"On the modeled busy grid, fan timer {TIMER} expired and rearmed to {current['deadline']}. "
          f"{(current['deadline'] - now) * 1000 / 2**32:.3f} simulated ms remain across {len(PATH) + 24} traces.")
    chronology = later + rows + extension + grid + repoll + timed + buffer_rows + beacon + retry + client + snmp
    power_gap = power_remaining(chronology, now)
    for field in ("task", "selected", "next_task"):
        try:
            power_remaining([*chronology, {"event": "native task switch", field: 0x23990000}], now)
        except AssertionError:
            continue
        raise AssertionError(field)
    wake_rows = load_rows(EXPECTED.with_name("power-wake.ndjson.gz"))
    current, now = power_wake(wake_rows, current, now, now + power_gap)
    print(f"After the power manager wakes and starts two children, fan timer {TIMER} has "
          f"{(current['deadline'] - now) * 1000 / 2**32:.3f} simulated ms remaining. "
          "This deadline does not predict the first PWM command.")

    previous = matching(wake_rows, "idle clock delivery")[-1]
    assert previous["now"] == now
    continuation = []
    for name in ("power-monitor", "power-api-trial", "power-registration-trial"):
        continuation.extend(load_rows(EXPECTED.with_name(name + ".ndjson.gz")))
    gap = through_registration(current, previous, continuation)
    assert gap == 90121299
    for extra in (dict(event="native task switch", next_task=FAN),
                  dict(event="timer blocked into idle", task=FAN, handle=TIMER),
                  dict(event="modeled runnable clock sample"),
                  dict(event="idle clock delivery", counter=69838586, deadline=now + 1, now=current["deadline"])):
        try:
            through_registration(current, previous, [*continuation, extra])
        except AssertionError:
            continue
        raise AssertionError(extra)
    print(f"After the linked power API observation and its clock delivery, "
          f"{gap * 1000 / 2**32:.3f} simulated ms remain until the fan timer deadline.")
