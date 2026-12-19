"""Verify HEALTH's first two event transfers and its return to platform initialization."""

from pathlib import Path
import sys

from check_event_delivery import EXPECTED as DELIVERY, PUBLICATION, RESUME, after_publication, load_rows, matching
from check_health_events import LOOKUP, RELOAD

EXPECTED = PUBLICATION.with_name("health-event-return.ndjson.gz")
INSTRUCTION = "HEALTH event client instruction"
TRANSFER = "single descriptor event transfer"


def after_delivery(path: Path, delivery: list[dict]) -> list[dict]:
    observed = after_publication(path, load_rows(PUBLICATION))
    assert observed[:len(delivery)] == delivery
    return observed[len(delivery):]


def check_peers(delivery: list[dict], rows: list[dict]) -> None:
    """Check the new synthetic input and the semaphore reacquired across the checkpoint."""
    nvdimm = delivery[-1]["selected"]
    assert rows[0]["event"] == RESUME and rows[0]["task"] == nvdimm and rows[0]["partition"] == 47
    accesses = [r for r in rows if r["event"] in ("modeled NVDIMM word", "NVDIMM store without effect")]
    assert all(r["task"] == nvdimm for r in accesses)
    assert [(r["pc"], r["physical"], r["value"]) for r in accesses] == [
        (0x1350C, 0x8000011C, 0), (0x13528, 0x8000011C, 256), (0x1352C, 0x800000FC, 0),
        (0x13540, 0x800000FC, 0), (0x13548, 0x8000011C, 0)]
    sleep, = matching(rows, "native peer timer wait", task=nvdimm)
    assert sleep["remaining_q32"] == 5 << 32 and rows.index(sleep) > rows.index(accesses[-1])
    before, = matching(delivery, "native snmp semaphore acquire")
    after, = matching(rows, "native snmp semaphore acquire")
    assert before["depth"] == 1 and after["depth"] == 2
    assert all(before[k] == after[k] for k in ("task", "owner", "record", "handle"))


def check_events(wait: dict, start: dict, rows: list[dict]) -> None:
    """The saved task field during copy and the CPU's R0 on resume are different observations."""
    health = wait["task"]
    wake, = matching(rows, "HEALTH event timer elapsed", task=health)
    assert wake["timer"] == wait["timer"] == start["timer"]
    assert wake["now"] == wake["deadline"] == wait["deadline"] == start["deadline"]
    assert wake["frame"] == start["frame"] and wake["attempt"] == start["attempt"] == 5
    assert wake["counter"] == 34_077_042
    frames = matching(rows, RESUME, task=health)
    assert len(frames) == 2 and frames[0]["entry"] == wake["frame"][1]
    lookup, = matching(rows, LOOKUP, task=health, name="iLOEvents")
    binding, = matching(rows, "provider binding resolved by endpoint", task=health, name="iLOEvents")
    assert lookup["response_word"] == 0 and lookup["descriptor"] == start["descriptor"]
    assert lookup["handle"] == binding["handle"] and lookup["target"] == binding["endpoint"]
    assert lookup["reference"] == binding["reference"]
    first, second = matching(rows, TRANSFER, client=health)
    assert first["task"] == second["task"] == binding["worker"]
    assert first["receive"] == second["receive"] == binding["receive"]
    assert first["count"] == second["count"] == 40
    assert first["message"] == [2, 0, 0, 0, 0, 0, 0, 126, 0, 0] and first["operation"] == 152
    assert second["message"] == [4, 0, 0, 0, 0, 0, 0, 128, 0, 0] and second["operation"] == 59
    assert first["saved_r0"] == lookup["handle"] and second["saved_r0"] == 58
    queued, = matching(rows, "provider client send", task=health, name="iLOEvents")
    assert queued["request"] == first["request"] == second["request"]
    assert queued["worker"] == binding["worker"] and queued["peer"] == 127 and queued["depth"] == 1
    call, = matching(rows, INSTRUCTION, task=health, pc=0x7E3A8)
    sent, = matching(rows, INSTRUCTION, task=health, pc=0x7E3AC)
    caller, = matching(rows, INSTRUCTION, task=health, pc=0x699D0)
    second_return, = matching(rows, INSTRUCTION, task=health, pc=0x7E488)
    assert call["r0"] == lookup["handle"] and call["sp"] == sent["sp"]
    assert sent["r0"] == caller["r0"] == second_return["r0"] == 0
    assert caller["sp"] - sent["sp"] == 156
    # The task can resume twice at an identical address with identical page metadata.
    position = {id(row): index for index, row in enumerate(rows)}
    resume = rows[position[id(frames[1])] + 1]
    assert resume["event"] == INSTRUCTION and resume["task"] == health
    assert resume["pc"] == frames[1]["entry"] == 0x1780A28 and resume["r0"] == 0
    order = [wake, frames[0], lookup, call, binding, first, sent, caller, queued, second,
             frames[1], resume, second_return]
    positions = [position[id(row)] for row in order]
    assert positions == sorted(set(positions))


def check_registration(health: int, physical: int, rows: list[dict]) -> None:
    page, = matching(rows, "HEALTH platform page after reload", task=health)
    assert (page["physical"], page["local"], page["size"], page["pc"]) == (physical, 0x191000, 1, 0x6E4F8)
    allocation, offer, request, receipt, reply = rows[-5:]
    assert rows.index(page) < len(rows) - 5
    assert allocation["event"] == "initial task supervisor reply" and allocation["partition"] == 8
    assert (allocation["operation"], allocation["status"]) == (93, 0)
    assert offer["event"] == "local semaphore offered" and offer["name"] == request["name"] == "SAWBASE"
    assert offer["task"] == request["task"] == reply["task"] == health
    assert allocation["r3"] == offer["semaphore"] == reply["handle"]
    assert request["event"] == "SAWBASE registration submitted" and request["operation"] == 152
    assert receipt["event"] == "manager received sender payload" and receipt["size"] == len(b"reglink name=SAWBASE\0")
    assert reply["event"] == "SAWBASE registration reply" and reply["cursor"] == request["descriptor"] + 32
    assert (reply["transferred"], reply["response_word"], reply["resume"]) == (1, 0, 0x1780A28)


def check_controls(delivery, start, physical, rows):
    for label, field, match in (
        ("HEALTH event timer elapsed", "deadline", {}),
        (LOOKUP, "handle", {"task": delivery[-1]["task"]}),
        (TRANSFER, "message", {"operation": 152}),
        (TRANSFER, "receive", {"operation": 59}),
        (INSTRUCTION, "r0", {"pc": 0x699D0}),
        (INSTRUCTION, "r0", {"pc": 0x7E488}),
        ("HEALTH platform page after reload", "physical", {}),
        ("SAWBASE registration reply", "cursor", {}),
    ):
        row = matching(rows, label, **match)[0]
        altered = rows.copy()
        value = row[field]
        altered[rows.index(row)] = dict(row, **{field: value[::-1] if isinstance(value, list) else value + 1})
        try:
            check_events(delivery[-1], start, altered)
            check_registration(delivery[-1]["task"], physical, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {label} field {field}")


if __name__ == "__main__":
    earlier = load_rows(DELIVERY)
    archived = load_rows(EXPECTED)
    observed = after_delivery(Path(sys.argv[1]), earlier) if len(sys.argv) == 2 else archived
    last_wait = matching(load_rows(PUBLICATION), "HEALTH event timer pending")[-1]
    locked, = matching(load_rows(RELOAD)[-1], "HEALTH locked platform read", local=0x191000)
    check_peers(earlier, observed)
    check_events(earlier[-1], last_wait, observed)
    check_registration(earlier[-1]["task"], locked["physical"], observed)
    assert observed == archived
    check_controls(earlier, last_wait, locked["physical"], observed)
    print("Verified fifth wake, HEALTH events 126 and 128, both zero returns and SAWBASE registration.")
