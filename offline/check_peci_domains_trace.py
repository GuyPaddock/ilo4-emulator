"""Relate HEALTH domain selection, peer activity, timeout and CPU activation."""

import sys

from check_peci_start_trace import IDENTITY, RESUME, SUPERVISOR, SWITCH, load_rows, matching, single
from check_peci_clients_trace import verify
from check_peci_wait_trace import EXPECTED as FIRST_WAIT, WAIT, WRITE
from check_peci_timeout_trace import EXPECTED as FIRST_TIMEOUT, FINAL, FRAME, QUEUE, RESTORE, RESULT, SAMPLE, TICK

EXPECTED = FIRST_TIMEOUT.with_name("peci-domains.ndjson.gz")
EXAMINED = "HEALTH domain examined"
CALL = "HEALTH domain package call"
RETURN = "HEALTH domain returned"
FINISHED = "HEALTH domain scan finished"
ATTACH = "CHIF client attached"
BUSY = "busy TM_SVC lookup"
PREPARE = "HEALTH next child prepared"
ACTIVATE = "HEALTH child activated"
READY = "CPU ready"


def dispatches(rows, previous):
    starts = [i for i, r in enumerate(rows) if r["event"] == RESUME]
    assert len(starts) == 721 and len(matching(rows, SWITCH)) == 171
    assert starts[0] == 0 and rows[0]["task"] == previous["next_task"] and rows[0]["entry"] == previous["pc"]
    for a, b in zip(starts, starts[1:]):
        transitions = [r for r in rows[a:b] if r["event"] in (SWITCH, TICK)]
        assert len(transitions) == 1 and transitions[0]["task"] == rows[a]["task"]
        step = transitions[0]
        if step["event"] == SWITCH:
            assert (step["next_task"], step["pc"]) == (rows[b]["task"], rows[b]["entry"])


def peers(rows):
    latch = single(rows, "GPIO modeled latch change")
    assert (latch["physical"], latch["previous"], latch["value"]) == (0xD1000004, 0, 128)
    restart = single(rows, "supervisor restart")
    assert (restart["operation"], restart["prior_r3"], restart["next_r3"]) == (0, 3, 2)
    blocked = single(rows, "CHIF handler blocked after rejected post")
    assert blocked["selected"] == restart["task"] == single(rows, "CHIF initial task suspended")["task"]
    assert single(rows, RESUME, task=restart["task"], entry=restart["pc"])["partition"] == 11
    assert single(rows, SUPERVISOR, partition=11, handle=342, operation=59)["status"] == 9
    clients = matching(rows, ATTACH)
    assert [(e["partition"], e["number"], e["first"], e["source_handle"]) for e in clients] == [
        (7, 18, 123, 365), (8, 16, 194, 369), (34, 17, 202, 373)]
    for e in clients:
        assert (e["offset"], e["value"]) == (24, 2)
        single(rows, "runtime resource lookup reply", name=f'CHIF_SVC_MSGQ_{e["number"]}',
               task=e["task"], response_word=0)
    busy = matching(rows, BUSY)
    assert [e["task"] for e in busy] == [e["task"] for e in clients[1:]]
    assert all(e["active"] == clients[0]["task"] and e["name"] == "TM_SVC" for e in busy)
    for field in ("server", "worker", "target", "peer", "receive"):
        assert busy[0][field] == busy[1][field]


def check(rows, first, prior):
    assert len(rows) == 4169
    dispatches(rows, prior[-2])
    peers(rows)
    task = first["task"]
    assert [(r["index"], r["target"], r["gate"], r["status"]) for r in matching(rows, RETURN, task=task)] == [
        (0, 0x30, 1, 5), (1, 0x31, 1, 5)]
    examined = matching(rows, EXAMINED, task=task)
    assert [(r["index"], r["address"], r["target"], r["gate"]) for r in examined] == [
        (i, 0xD8EE0 + 16*i, 0x31 if i == 1 else 0, int(i == 1)) for i in range(1, 16)]
    call = single(rows, CALL, task=task)
    assert (call["index"], call["args"], call["value"]) == (1, [49, 5, 1, 4], 1)
    writes = matching(rows, WRITE, task=task)
    assert [(r["physical"], r["width"], r["value"]) for r in writes] == [
        (0x80000404, 4, 0xFFFFFFFF), (0x80000580, 1, 0),
        *((0x80000500 + i, 1, x) for i, x in enumerate(bytes.fromhex("a500050100010000001f"))),
        (0x80000400, 4, 0x010A3101)]
    second = single(rows, WAIT, task=task)
    assert second["alias"] == 193 and second["reference"] != first["reference"]
    for key in ("original", "target", "node", "timer", "pending"):
        assert first[key] == second[key]
    assert second["now"] == prior[-1]["now"] == first["deadline"]
    assert second["deadline"] - second["now"] == 1 << 31
    samples = matching(rows, SAMPLE)
    assert [r["delay"] for r in samples] == [1000]*499 + [951]
    assert all(r["counter"] == r["base"] + r["delay"] and r["health_deadline"] == second["deadline"] for r in samples)
    assert matching(rows, TICK)[-1]["now"] == second["deadline"]
    frame = single(rows, FRAME)
    assert frame["timer_root"] == 0 and frame["device_root"] == second["node"]
    assert frame["sp"] == single(prior, FRAME)["sp"]
    for event in (QUEUE, RESTORE, RESULT):
        assert matching(rows, event) == matching(prior, event)
    final = single(rows, FINAL)
    assert final == dict(event=FINAL, task=task, node=second["node"], reference=193 << 6, now=second["deadline"])
    end = single(rows, FINISHED, count=16, task=task)
    prepared, delivery, reply, active, ready = (single(rows, e) for e in
        (PREPARE, "HEALTH handler delivery", "HEALTH handler reply", ACTIVATE, READY))
    assert ready == rows[-1] and ready["parent"] == prepared["parent"] == task
    assert ready["name"] == "cpu" and ready["handle"] == 205 and ready["entry"] == 0x40538
    assert ready["stack"] == [0xE000, 0xEEC4] and len(ready["frames"]) == 1
    for key in IDENTITY:
        assert prepared[key] == delivery[key] == active[key] == ready[key]
    assert prepared["state"] == 4 and active["state"] == 0 and active["priority"] == 127
    assert reply["child"] == ready["child"] and (delivery["tx"], delivery["rx"]) == (reply["tx"], reply["rx"])
    assert [r["kind"] for r in delivery["transfers"]] == [6, 1, 2, 2]
    assert delivery["transfers"][0]["source"] == ready["handle"]
    assert not matching(rows, RESUME, task=ready["child"])
    sequence = [matching(rows, RETURN)[0], examined[0], call, writes[-1], second, frame, final,
                matching(rows, RETURN)[1], *examined[1:], end, prepared, delivery, reply, active, ready]
    positions = {id(r): i for i, r in enumerate(rows)}
    assert all(positions[id(a)] < positions[id(b)] for a, b in zip(sequence, sequence[1:]))


if __name__ == "__main__":
    first = single(load_rows(FIRST_WAIT), WAIT)
    prior = load_rows(FIRST_TIMEOUT)
    changes = [(EXAMINED, "gate"), (RETURN, "status"), (CALL, "index"), (WRITE, "value"), (WAIT, "alias"),
               (WAIT, "target"), (WAIT, "deadline"), (SAMPLE, "delay"), (FRAME, "device_root"), (QUEUE, "operation"),
               (RESTORE, "pc"), (RESULT, "status"), (FINAL, "reference"), (ATTACH, "first"), (BUSY, "peer"),
               (SWITCH, "pc"), (FINISHED, "count"), (PREPARE, "state"), (ACTIVATE, "priority"), (READY, "child")]
    verify(EXPECTED, "PECI_DOMAINS", lambda rows: check(rows, first, prior), changes,
           sys.argv[1] if len(sys.argv) == 2 else None)
