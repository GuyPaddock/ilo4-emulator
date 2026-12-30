"""Verify populated EEPROM retries from the indexed discovery window to the caller."""

import json
from pathlib import Path
import sys

import check_client_timers as clients
import check_dhcp6_client_trace as dhcp
import check_eeprom_cycles as polls
import check_eeprom_frames as frames
import check_eeprom_return as caller
import check_ers_wait as ers
import check_service_chain as chain
import check_volume_discovery as discovery
import check_volume_retry as retry
import check_worker_delays_trace as workers
from check_thermal_workers_trace import RESUME, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = discovery.EXPECTED.with_name("volume-return.ndjson.gz")
TIMER = 214


def recording(path: Path) -> Rows:
    """Require an unchanged indexed schedule before taking the five new observations."""
    prior = discovery.read_prior(discovery.EXPECTED)
    assert discovery.recording(path) == [prior[i]["events"] for i in (0, 1, 3)]
    with path.open() as stream:
        return [json.loads(line.partition(" ")[2]) for line in stream if line.startswith("VOLUME_POLL ")]


def check_return(rows: Rows, pair: dict, start: dict, launch: dict) -> None:
    """Verify the last device result, stack unwind and caller resume without another send.

    Args:
        rows: Last attempt through the return to the messaging task.
        pair: Original populated request objects.
        start: Blocked poll at count one.
        launch: Messaging task activation and stack bounds.
    """
    queue = dict(client=pair["client"], worker=pair["worker"], rtc=pair["waiting"],
                 server=pair["server"], rx=pair["rx"], request=pair["tx"], tx=pair["queued"])
    before, after = polls.check_attempt(rows, queue, start, 1, 0, timer_handle=TIMER)
    assert not matching(rows, polls.RETRYING)
    failed, exhausted = matching(rows, polls.POLL)
    first, last = matching(rows, polls.FRAME)
    for frame, poll in ((first, failed), (last, exhausted)):
        assert frame["task"] == poll["task"] == launch["child"] == pair["client"]
        assert (frame["pc"], frame["count"]) == (poll["pc"], poll["count"])
        assert launch["bottom"] <= frame["sp"] < launch["sp"]
        frames.check_stack(frame["frames"], launch["sp"], frame["sp"], False)
    assert (exhausted["pc"], exhausted["count"]) == (0x17610, 0)
    _, sp, link, _ = last["frames"][1]
    returned = single(rows, caller.RETURN, task=launch["child"], pc=link, result=1, sp=sp)
    ordered(rows, first, failed, before, last, exhausted, returned, after)
    assert rows[-1] is after


def check_clock(rows: Rows, previous: dict) -> dict:
    """Bind every delivered Q32 sample to the busy or idle counter increment."""
    last = previous
    for i, row in enumerate(rows):
        if row["event"] == retry.SAMPLE:
            assert row["base"] == last["counter"] and row["delay"] == 1000
            assert rows[i + 1]["event"] == retry.TICK and rows[i + 1]["counter"] == row["counter"]
        if row["event"] == retry.TICK:
            delay = rows[i - 1]["delay"] if i and rows[i - 1]["event"] == retry.SAMPLE else 1
            assert row["counter"] == last["counter"] + delay
            assert abs((row["now"] - last["now"]) * 1000000 - (delay << 32)) < 2000000
            last = row
    assert last["now"] == rows[-1]["now"]
    return last


def check_clients(rows: Rows, first: Rows, initial: int) -> list[int]:
    """Track four callers across observation boundaries using their own timers.

    Args:
        rows: Complete attempts from the requeue at five through the caller return.
        first: Original task, descriptor and stack observations.
        initial: Q32 time at the blocked request.

    Returns:
        Retry counts for the fan, HEALTH parent, power parent and host parent.
    """
    fan = first[-2]["task"]
    parent = matching(first, polls.WAIT, handle=66)[0]["task"]
    handles = {fan: 407, parent: 66, 0x23990000: 47, 0x2361E000: 47}
    deadline = dict.fromkeys(handles, initial)
    pending = set()
    counts = dict.fromkeys(handles, 0)
    now = initial
    for row in rows:
        if row["event"] == retry.TICK:
            now = row["now"]
        task = row.get("task")
        if task not in handles:
            continue
        if row["event"] == chain.LOOKUP:
            assert task not in pending and now >= deadline[task]
            if counts[task]:
                assert now - deadline[task] < (1 << 32) // 1000
            else:
                assert now - initial < polls.DELAY
            pending.add(task)
            counts[task] += 1
        elif row["event"] in (polls.WAIT, polls.BLOCK):
            assert task in pending and row["handle"] == handles[task]
            assert row["remaining_q32"] == polls.DELAY
            pending.remove(task)
            deadline[task] = now + polls.DELAY
    assert not pending and all(stop > now for stop in deadline.values())
    for task, count in counts.items():
        chain.check_repeated(rows, first, task, count)
    return list(counts.values())


def check_backlog(rows: Rows, original: Rows) -> None:
    """Verify opposite GPIO queue order with the same two clients and receive object.

    Args:
        rows: Attempt spanning the later direct BLACKBOX send.
        original: The indexed window with a direct VRD send.
    """
    early = single(original, discovery.BACKLOG)
    queue = single(rows, polls.BACKLOG, paired=early["task"], request=early["tx"],
                   server=early["server"], tx=early["request"], rx=early["rx"])
    vrd, worker = queue["task"], queue["worker"]
    assert queue["members"] == [[5, vrd, queue["request"]]]
    assert queue["selected"] == worker == 0x23240000 and vrd == 0x22601000
    index = rows.index(queue)
    assert rows[index - 1]["event"] == SWITCH and rows[index - 1]["next_task"] == worker
    assert rows[index - 1]["task"] == vrd and rows[index - 1]["handle"] == 135
    assert rows[index + 1]["event"] == RESUME and rows[index + 1]["task"] == worker
    assert rows[index + 1]["entry"] == rows[index - 1]["pc"]
    sequence = []
    for sender, request, length in ((queue["paired"], queue["tx"], 2), (vrd, queue["request"], 128)):
        send = single(rows, polls.COPY, task=sender, worker=worker, tx=request, rx=queue["rx"], length=12)
        reply = single(rows, polls.COPY, task=worker, worker=sender, rx=request, tx=queue["rx"], length=515)
        assert (send["reply"], reply["reply"]) == (0, 1)
        if sender == vrd:
            receive = rows[rows.index(send) + 1]
            assert receive["event"] == "initial task supervisor reply" and receive["partition"] == 14
            assert (receive["handle"], receive["operation"], receive["status"]) == (53, 59, 0)
        else:
            assert rows.index(send) < index < rows.index(reply)
        data = rows[rows.index(send) + 1:rows.index(reply)]
        clear = single(data, discovery.STORE, task=worker, offset=184, width=2, value=0, pc=0x10A68)
        reads = matching(data, discovery.GPIO, offset=184)
        assert [r["value"] for r in reads] == [i << 8 for i in range(length)]
        assert all((r["task"], r["pc"], r["width"]) == (worker, 0x10A78, 2) for r in reads)
        sequence.extend((send, clear, reads[0], reads[-1], reply))
    ordered(rows, *sequence)


def check_dispatches(rows: Rows) -> None:
    """Verify native switches, idle returns and four same-worker filesystem resumptions."""
    starts = [i for i, row in enumerate(rows) if row["event"] == RESUME]
    assert starts[0] == 0 and len(starts) == 23023
    assert (rows[0]["task"], rows[0]["entry"]) == (0x2264B000, 0x1780A28)
    replies = []
    switches = 0
    for begin, end in zip(starts, starts[1:]):
        current, following = rows[begin], rows[end]
        edges = [r for r in rows[begin:end] if r["event"] in (SWITCH, retry.TICK)]
        if not edges:
            prepared, completed = rows[end - 2:end]
            assert completed["event"] == caller.REPLY and completed["status"] == 0
            assert completed["worker"] == current["task"] == following["task"] == 0x22D3F000
            assert following["entry"] == 0x1780A70 and completed["resume"] == 0x1780A28
            partition = 25 if completed["task"] == 0x240A0000 else 31
            assert prepared["event"] == f"partition {partition} filesystem reply prepared"
            assert prepared["task"] == completed["worker"] and completed["first_bytes"] == 16
            replies.append((completed["task"], prepared["command"], completed["second_bytes"]))
            continue
        assert len(edges) == 1 and edges[0]["task"] == current["task"]
        edge = edges[0]
        if edge["event"] == SWITCH:
            assert (edge["next_task"], edge["pc"]) == (following["task"], following["entry"])
            switches += 1
    assert switches == 6202
    assert replies == [(0x240A0000, 4, 0), (0x2477F000, 8, 0), (0x2477F000, 12, 144), (0x2477F000, 9, 0)]


def check_peers(reports: Rows) -> None:
    """Correlate the filesystem request, RTC timeout and asynchronous send by task."""
    first, second = [r["events"] for r in reports[:2]]
    owner = single(first, workers.OCCUPIED, task=0x225A5000, operation=150, handle=64)
    assert owner["owner"] == discovery.read_prior(retry.EXPECTED)[-1]["waiting"]
    workers.check_callback([owner, *second])
    callback = single(second, "RTC timer callback frame", address=0x14002B34,
                      physical=0x225A6000, task=owner["task"])
    activation = single(discovery.read_prior(frames.TASKS), "provider activation request", name="IdleTask")
    source = single(second, clients.SOURCE, task=activation["child"], worker=0x22D3F000)
    reply = single(second, "NetworkService reply delivered", receiver=0x2256E000, destination=17624)
    ordered(second, source, callback, reply)
    begin = next(i for i in range(second.index(reply), len(second))
                 if second[i]["event"] == SWITCH and second[i]["next_task"] == reply["receiver"])
    end = next(i for i in range(begin, len(second)) if second[i]["event"] == dhcp.IDLE)
    request = second[begin + 1:end + 1]
    dhcp.check(request, second[begin])
    third = reports[2]["events"]
    clients.check_client(second[end + 1:] + third, request)
    clients.check_idle(second + third, activation)
    check_backlog(third, discovery.read_prior(discovery.EXPECTED)[-1]["events"])
    queued = single(discovery.read_prior(ers.USB), "task queued on endpoint", task=0x24F5B000, handle=62)
    ers.check_ers(reports[3]["events"], queued)
    previous = single(third, clients.NEXT, handle=97)
    final = reports[4]["events"]
    freed = single(final, clients.RELEASE, task=previous["task"], handle=97,
                   request=previous["request"], sender_peer=0)
    assert freed["receiver_peer"] != previous["request"]
    pending = single(final, clients.NEXT, task=previous["task"], handle=101, receiver=previous["receiver"])
    assert pending["request"] != previous["request"]
    ordered(final, freed, pending)


def check(reports: Rows) -> tuple[list[int], list[int]]:
    """Verify one uninterrupted history, including the attempt split by the observation window."""
    prior = discovery.read_prior(discovery.EXPECTED)[-1]["events"]
    start = matching(prior, polls.BOUNDARY)[-1]
    prefix = prior[prior.index(start) + 1:-5]
    sample = prior[-6]
    assert sample["event"] == retry.TICK
    first = discovery.read_prior(retry.EXPECTED)
    pair = first[-1]
    launch = frames.dispatch(discovery.read_prior(frames.TASKS))
    elapsed = []
    for count, report in zip(range(4, -1, -1), reports, strict=True):
        assert report["count"] == count
        events = report["events"]
        rows = prefix + events if count == 4 else events
        sample = check_clock(events, sample)
        stage = str(count) if count else "return"
        assert report["snapshot"] == [dict(prior[-5], stage=stage, now=sample["now"]),
                                      *prior[-4:-1], dict(prior[-1], counter=sample["counter"])]
        if count:
            discovery.check_poll(rows, pair, start, count + 1, TIMER, launch)
            chain.poll_intervals(rows, start, pair["worker"])
        else:
            check_return(rows, pair, start, launch)
        elapsed.append(sample["now"] - start["now"])
        start = rows[-1]
    check_peers(reports)
    all_rows = prefix + [row for report in reports for row in report["events"]]
    check_dispatches(all_rows)
    counts = check_clients(all_rows, first, matching(prior, polls.BOUNDARY)[-1]["now"])
    assert counts == [121] * 4
    return elapsed, counts


def controls(reports: Rows) -> None:
    """Exercise semantic checks with individual corruptions before comparing the archive."""
    cases = [
        (1, polls.ACK, "tx", {}), (0, polls.RETURN, "status_word", {}),
        (0, polls.POLL, "count", {}), (0, polls.RETRYING, "request", {}),
        (0, chain.LOOKUP, "descriptor", {"partition": 20, "name": "hostService"}),
        (0, chain.STACK, "result", {"task": 0x229EE000}),
        (0, polls.WAIT, "remaining_q32", {"handle": 407}),
        (0, discovery.DIRECTORY, "now", {}),
        (1, clients.SOURCE, "worker", {}),
        (1, "RTC timer callback frame", "address", {}), (1, dhcp.COPY, "physical", {}),
        (1, discovery.startup.LOCK, "owner", {"handle": 87}),
        (2, polls.BACKLOG, "request", {}), (2, discovery.GPIO, "value", {"value": 32512}),
        (2, discovery.startup.TABLE, "counter", {}), (3, retry.TICK, "counter", {}),
        (3, ers.ERS, "sp", {}), (4, clients.RELEASE, "request", {}),
        (4, caller.REPLY, "second_bytes", {"task": 0x2477F000}),
        (4, polls.FRAME, "sp", {}), (4, polls.BOUNDARY, "semaphore", {}),
        *((4, caller.RETURN, key, {}) for key in ("task", "pc", "sp", "result")),
    ]
    for index, event, field, filters in cases:
        report = reports[index]
        row = matching(report["snapshot"] + report["events"], event, **filters)[0]
        row[field] ^= 1
        try:
            check(reports)
        except AssertionError:
            continue
        finally:
            row[field] ^= 1
        raise AssertionError((index, event, field))
    print("Rejected", len(cases), "mutations.")


def main(paths: list[str]) -> None:
    """Check archived evidence or compare a fresh cold start to the same evidence."""
    assert __debug__ and len(paths) in (0, 1)
    expected = load_rows(EXPECTED)
    reports = recording(Path(paths[0])) if paths else expected
    elapsed, counts = check(reports)
    controls(reports)
    assert reports == expected
    print("Full attempts in simulated milliseconds", [round(t * 1000 / (1 << 32), 3) for t in elapsed])
    print("Fan, HEALTH parent, power parent and host parent retries", counts)
    print("Matched populated poll reports", [len(report["events"]) for report in reports])


if __name__ == "__main__":
    main(sys.argv[1:])
