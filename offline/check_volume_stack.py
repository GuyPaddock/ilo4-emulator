"""Follow populated HEALTH and its peers up to the STACKVAS parent wake."""

from pathlib import Path
import sys

from check_log_queue import check_adr, check_service
from check_rom_trace import check_eeprom, check_queue_clients, check_response
from check_split_retries import INTERVAL, check_lookup_wait
from check_stack_poll import check_buffer, check_logs, check_poll
from check_volume_retries import (
    ELAPSED, EXPECTED as RETRIES, HEALTH, PENDING, PREVIOUS, RESUME, SAMPLE, WAKE, Rows,
    after_submission, check as check_retries, load_rows, matching, ordered, single,
)

EXPECTED = RETRIES.with_name("volume-stack.ndjson.gz")
SLEEP = "STACKVAS startup sleep pending"
AWAKE = "STACKVAS startup sleep resumed"


def check_network(previous: Rows, rows: Rows) -> None:
    """Link the counter increments to HEALTH's original wait rather than peer timers.

    Args:
        previous: Occupied recording ending with the wait 23 table observation.
        rows: Ordered events that follow the observation.
    """
    wait = matching(previous, PENDING, task=HEALTH)[-1]
    assert wait["attempt"] == 23
    pending = matching(rows, PENDING, task=HEALTH)
    elapsed = matching(rows, ELAPSED, task=HEALTH)
    samples = matching(rows, SAMPLE, task=HEALTH, stage="network wake")
    assert len(pending) == len(elapsed) == len(samples) == 47
    positions = {id(row): i for i, row in enumerate(rows)}
    start = 0
    for attempt, (sample, wake, following) in enumerate(zip(samples, elapsed, pending, strict=True), 23):
        assert sample["counter"] == wake["counter"] and positions[id(sample)] < positions[id(wake)]
        assert wake["attempt"] == wait["attempt"] == attempt and following["attempt"] == attempt + 1
        assert wake["timer"] == wait["timer"] == following["timer"]
        assert wake["frame"] == wait["frame"] == following["frame"]
        assert wake["deadline"] == wait["deadline"] and 0 <= wake["now"] - wait["deadline"] <= 4295
        assert wake["now"] == following["now"] and following["deadline"] - following["now"] == INTERVAL
        assert wait["descriptor"] == following["descriptor"]
        end = positions[id(following)]
        turn = rows[start:end]
        frames = matching(turn, RESUME, task=HEALTH)
        assert positions[id(wake)] < positions[id(frames[0])]
        idle = following["attempt"] in (24, 25, 26, 40, 47, 54, 61)
        if idle:
            assert turn[-2]["deadline"] == following["deadline"]
        else:
            next_task = rows[end + 1]
            assert next_task["event"] == RESUME and next_task["task"] == turn[-1]["next_task"]
        check_lookup_wait(turn, HEALTH, attempt, wait["timer"], wait["descriptor"], wake["counter"],
                          wait["frame"][1], synchronous=attempt < 26, handoff="idle" if idle else "peer")
        wait, start = following, end + 1


def check_sleep(previous: Rows, rows: Rows) -> None:
    """Verify the poll decision, timer identity and the delayed return to STACKVAS.

    Args:
        previous: Populated startup with the earlier one-second waits.
        rows: Continuation through selection of the sleeping parent.
    """
    pending = single(rows, SLEEP)
    parent = pending["task"]
    prior = single(previous, "timer blocked into idle", partition=2, task=parent, handle=45)
    five = single(rows, "native peer timer wait", task=parent, handle=45, remaining_q32=5 << 32)
    index = rows.index(five)
    check_poll(previous, rows[:index + 1])
    resumed = single(rows, AWAKE, task=parent)
    assert prior["record"] == pending["timer"] == resumed["timer"]
    assert pending["attempt"] == 37 and resumed["attempt"] == 70
    assert pending["deadline"] == resumed["deadline"] <= resumed["now"]
    assert resumed["now"] - resumed["deadline"] < (1 << 32) // 1000
    assert 0 < pending["remaining_q32"] == pending["deadline"] - pending["now"] < 5 << 32
    assert not matching(rows[index+1:rows.index(resumed)], RESUME, task=parent)
    waits = matching(rows, PENDING, task=HEALTH)
    positions = {id(row): i for i, row in enumerate(rows)}
    for marker in (pending, resumed):
        current = [w for w in waits if positions[id(w)] < positions[id(marker)]][-1]
        assert marker["attempt"] == current["attempt"]
        assert current["now"] <= marker["now"] < current["deadline"]
    ordered(rows, five, pending, resumed)


def check_services(rows: Rows) -> None:
    """Bind queue initialization and the ROM response to their original callers.

    Args:
        rows: Schedule after the 23rd HEALTH wait.
    """
    check_buffer(rows)
    check_logs(rows, 3, complete=True)
    check_service(rows)
    dispatch = single(rows, "HEALTH waiting at ADR monitor dispatch", task=HEALTH)
    delivery = single(rows, "NVDIMM ROM request delivered")
    start, end = rows.index(dispatch), rows.index(delivery) + 1
    check_adr(dispatch, rows[start+1:end], synchronous_restart=True)
    check_response(rows[start+1:end], rows[end:])
    check_queue_clients(rows[:start], rows[end:], order=("lcq_amail", "lcq_syslog"))
    check_eeprom(rows[end:])


def check(previous: Rows, rows: Rows) -> None:
    """Require the same physical table at lock release, every retry and STACKVAS selection.

    Args:
        previous: Trace through the third STACKVAS callback and network wait 23.
        rows: New observations in execution order.
    """
    reference = previous[-1]
    assert reference["event"] == SAMPLE and reference["stage"] == "network wait"
    samples = matching(rows, SAMPLE, task=HEALTH)
    assert samples[-1] is rows[-1] and samples[-1]["stage"] == "stack wake"
    assert rows[-2]["event"] == AWAKE and rows[-1]["counter"] == 42423293
    for sample in samples:
        assert all(sample[key] == reference[key] for key in ("table", "registers", "first", "count", "offsets"))
    check_sleep(previous, rows)
    check_network(previous, rows)
    check_services(rows)


def check_mutations(previous: Rows, rows: Rows) -> None:
    """Detect a wrong task, descriptor or reply without relying on file identity.

    Args:
        previous: Occupied predecessor.
        rows: Schedule to perturb and then restore.
    """
    for label, key in ((SAMPLE, "table"), (SLEEP, "remaining_q32"), (AWAKE, "deadline"),
                       ("STACKVAS poll instruction", "result"), ("log open result", "result"),
                       ("log queue semaphore receive", "ready"), ("ROM response read by client", "value"),
                       ("ADR store without effect", "value"), ("dlbuf transfer", "rx"),
                       (PENDING, "descriptor")):
        row = next(r for r in rows if r["event"] == label)
        value = row[key]
        row[key] = value ^ 1 if isinstance(value, int) else ""
        try:
            check(previous, rows)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"accepted altered {label} {key}")
        finally:
            row[key] = value


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous, wake, retries, rows = map(load_rows, (PREVIOUS, WAKE, RETRIES, EXPECTED))
    check_retries(previous, wake, retries)
    check(retries, rows)
    if len(sys.argv) == 2:
        assert after_submission(Path(sys.argv[1]), previous) == wake + retries + rows
    check_mutations(retries, rows)
    print(f"Checked {len(rows)} events, the retained fan table, log queues, ROM response and STACKVAS wake.")
