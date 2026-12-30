"""Check the ROM reply, queue clients, EEPROM polls and STACKVAS wake through wait 69."""

from pathlib import Path
import sys

from check_event_delivery import load_rows
from check_health_network_wait import ELAPSED, LOOKUP, PENDING, RESUME, SUPERVISOR, matching
from check_log_queue import ADR, EXPECTED as QUEUE
from check_split_retries import INTERVAL
from check_stack_poll import LOG, POLL, after_split, check_health

EXPECTED = ADR.with_name("health-rom-reply.ndjson.gz")
RESPONSE = "ROM response page verified"
READ = "ROM response read by client"
COPY = "native single-page service copy"


def after_adr(path):
    rows = after_split(path)
    cursor = 0
    for fixture in (POLL, LOG, QUEUE, ADR):
        expected = load_rows(fixture)
        assert rows[cursor:cursor + len(expected)] == expected
        cursor += len(expected)
    return rows[cursor:]


def check_response(previous, rows):
    pair, dispatched, delivered = previous[-3:]
    server, client = pair["worker"], pair["task"]
    assert dispatched["next_task"] == server and delivered["task"] == client
    assert rows[0]["event"] == "STACKVAS startup sleep pending"
    first = rows[1]
    assert first["event"] == RESUME and first["task"] == server and first["partition"] == 22
    assert first["entry"] == dispatched["pc"]
    response, = matching(rows, RESPONSE)
    read, = matching(rows, READ)
    i = rows.index(response)
    copy = rows[i - 1]
    assert copy["event"] == COPY and (copy["task"], copy["worker"]) == (server, client)
    assert (response["server"], response["client"]) == (server, client)
    assert response["request"] == copy["rx"] == delivered["request"]
    assert response["receive"] == copy["tx"] == delivered["receive"]
    assert (copy["reply"], copy["advance"], copy["length"], copy["declared"]) == (1, 16, 280, 280)
    assert response["length"] == copy["length"]
    prepared, = matching(rows, "ROM response descriptor selected")
    assert prepared["receive"] == delivered["receive"] and prepared["previous"] == delivered["target_cursor"]
    assert prepared["task"] == server and prepared["client_cursor"] == delivered["source_cursor"]
    assert prepared["cursor"] == 0x55590 and response["server_cursor"] == prepared["cursor"] + 16
    assert prepared["sha256"] == response["sha256"] and prepared["length"] == 280
    assert rows[i - 3] is prepared
    for call, op, argument in ((rows[i - 2], 106, prepared["cursor"]), (rows[i + 1], 66, prepared["cursor"]),
                               (rows[i + 2], 59, 89)):
        assert call["event"] == SUPERVISOR and call["partition"] == 22 and call["status"] == 0
        assert (call["handle"], call["operation"], call["r3"]) == (82, op, argument)
    repost = rows[i + 4]
    assert repost["event"] == "ROM service repost with pending receive"
    assert repost["task"] == server and repost["renewed"] == response["receive"] != repost["pending"]
    assert response["client_cursor"] == delivered["source_cursor"] + copy["advance"]
    j = rows.index(read)
    resumed, = matching(rows[i + 1:j], RESUME, task=client)
    assert resumed["partition"] == 47 and read["task"] == client
    assert read["prefix"] == resumed["prefix"]
    for field in ("local", "physical", "sha256"):
        assert response[field] == read[field]
    assert read["physical"] % 4096 == 0 and read["local"] % 4096 + response["length"] <= 4096
    assert 0 <= read["offset"] <= response["length"] - read["size"]
    assert i < j
    assert (read["pc"], read["size"], read["offset"], read["value"]) == (0x1DE04, 4, 0, 3)

    ref, = matching(rows, "provider client reference", task=client)
    send, = matching(rows, "provider client send", task=client, name="iLOEvents")
    reply, = matching(rows, "provider client reply", client=client)
    queued, = matching(rows, "task queued on endpoint", task=client)
    assert j < rows.index(ref) < rows.index(send) < rows.index(reply) < rows.index(queued)
    assert ref["tx"] == send["request"] == reply["request"] == queued["request"] == pair["request"]
    assert ref["rx"] == send["peer"] == reply["receive"] != pair["receive"]
    assert ref["worker"] == send["worker"] == reply["task"]
    assert (queued["endpoint"], queued["peer"]) == (ref["object_link"], ref["record"])


def check_queue_clients(queue: list[dict], rows: list[dict], *,
                        order: tuple[str, str] = ("lcq_syslog", "lcq_amail")) -> None:
    """Verify each client's page, store and wait in the scheduled order.

    Args:
        queue: Original registration trace.
        rows: Later client mappings and receive waits.
        order: Expected order of syslog and alert mail on this schedule.
    """
    indexes = [i for i, r in enumerate(rows) if r["event"] == "log queue client mapping"]
    assert tuple(rows[i]["name"] for i in indexes) == order
    for i in indexes:
        link = rows[i]
        submitted, = matching(queue, "service queue registration submitted", name=link["name"])
        stop = queue.index(submitted)
        region = matching(queue[:stop], "private RAM region mapped")[-1]
        assert link["owner"] == region["owner"] and link["targets"][0] == region["source"]
        assert link["physical"] == region["physical"] and link["sha256"] == queue[stop - 1]["sha256"]
        assert link["handles"] == [submitted[k] for k in ("source", "mutex", "ready")]
        assert len(set(link["targets"])) == 3
        bind, base = rows[i - 2:i]
        assert bind["operation"] == 21 and bind["r3"] == link["first_handle"]
        assert base["operation"] == 7 and base["r3"] == link["local"]
        assert base["handle"] == bind["handle"] == link["first_handle"] + 3
        store, sleep = rows[i + 1:i + 3]
        assert store["event"] == "log queue client store verified"
        assert store["name"] == link["name"] and store["physical"] == link["physical"]
        assert (store["pc"], store["offset"], store["previous"], store["value"]) == (0x1782F44, 32, 1, 2)
        assert store["task"] == sleep["task"] == link["task"]
        assert sleep["event"] == "idle clock delivery" and sleep["operation"] == 153
        assert sleep["handle"] == link["ready"] == link["first_handle"] + 2


def check_eeprom(rows):
    position = {id(row): i for i, row in enumerate(rows)}
    pairs = matching(rows, "EEPROM reply started")
    attempts = matching(rows, "EEPROM acknowledgement request")
    replies = matching(rows, COPY, length=1032)
    calls = matching(rows, COPY, length=1116)
    assert len(attempts) == len(pairs) == 2
    for pair, response, poll, call in zip(pairs, replies, attempts, calls, strict=True):
        assert pair["client"] == response["worker"] == poll["task"] == call["task"]
        assert pair["task"] == response["task"] == call["worker"]
        assert pair["receiver"] == response["rx"] == poll["tx"] == call["tx"]
        assert pair["sender"] == response["tx"] == poll["rx"] == call["rx"]
        assert response["status_word"] == 29 and response["reply"] == 1 and call["reply"] == 0
        assert poll["fields"] == [2, 0xA0, 0, 0] and poll["line"] == 207
        assert position[id(pair)] < position[id(response)] < position[id(poll)] < position[id(call)]
    insns = matching(rows, "EEPROM poll instruction")
    assert all(r["task"] == pairs[0]["client"] for r in insns)
    assert [(r["pc"], r["count"]) for r in insns] == [(0x175B8, 0), (0x175EC, 10), (0x175F0, 10), (0x175EC, 9)]
    assert insns[2]["r0"] == replies[1]["status_word"]


def check_stack(rows):
    sleeping, = matching(rows, "STACKVAS startup sleep pending")
    awake, = matching(rows, "STACKVAS startup sleep resumed")
    assert sleeping["attempt"] == 35 and awake["attempt"] == 67
    for key in ("task", "timer", "deadline"):
        assert sleeping[key] == awake[key]
    assert 0 < sleeping["deadline"] - sleeping["now"] == sleeping["remaining_q32"] < 5 << 32
    assert 0 <= awake["now"] - awake["deadline"] < (1 << 32) // 1000
    parent = awake["task"]
    pos = rows.index(awake)
    assert not matching(rows[:pos], RESUME, task=parent)
    first = rows[pos + 1]
    assert first["event"] == RESUME and first["task"] == parent and first["entry"] == 0x1780A28
    poll = matching(rows, "STACKVAS poll instruction", task=parent)
    assert [(r["pc"], r["result"]) for r in poll] == [
        (0x13CF4, 0), *[(0x13D1C, 1)] * 4, (0x13DA0, 1), (0x13FC0, 1), (0x13FC0, 0)]
    child, = matching(rows, "cold startup peer scheduled", name="IPv6CfgMaint")
    activation, = matching(rows, SUPERVISOR, partition=2, operation=54, handle=child["handle"])
    assert activation["status"] == 0
    assert pos < rows.index(poll[-1]) < rows.index(activation) < rows.index(child)
    before_lookup = rows[rows.index(activation) + 1:rows.index(child)]
    assert all(r["event"] == SUPERVISOR and r["partition"] == 2 and r["status"] == 0
               for r in before_lookup)
    assert [(r["handle"], r["operation"], r["r3"]) for r in before_lookup] == [
        (54, 88, 8), (1, 185, 0x3FC73), (1, 185, 0x3FC3F), (53, 178, 0x3F680)]
    switch, lookup, start = rows[rows.index(child) + 1:rows.index(child) + 4]
    assert switch["event"] == "native task switch" and switch["task"] == parent
    assert switch["next_task"] == child["task"] == start["task"]
    assert start["event"] == RESUME and start["entry"] == switch["pc"] == child["entry"] == 0x132DC
    wait, = matching(rows, "native peer timer wait", task=child["task"], handle=90)
    assert wait["remaining_q32"] == 5 << 32
    first_lookup, second = matching(rows, LOOKUP, task=parent, name="iLOService")
    assert first_lookup is lookup and lookup["response_word"] == second["response_word"] == 138
    assert lookup["descriptor"] == second["descriptor"]
    first_sleep, = matching(rows, "native peer timer wait", task=parent, handle=45)
    next_sleep, = matching(rows, "timer blocked into idle", task=parent, handle=45)
    assert first_sleep["remaining_q32"] == next_sleep["remaining_q32"] == INTERVAL
    assert next_sleep["record"] == awake["timer"]
    order = [lookup, start, wait, first_sleep, second, next_sleep]
    position = {id(row): i for i, row in enumerate(rows)}
    indexes = [position[id(r)] for r in order]
    assert indexes == sorted(set(indexes))


def check_retries(queue, rows):
    pending = matching(queue, PENDING)[-1]
    assert pending["attempt"] == 35 and rows[-1]["event"] == PENDING
    frames = matching(rows, RESUME, task=pending["task"])
    assert len(frames) == 68
    prefixes = {}
    for attempt, (first, second) in enumerate(zip(frames[::2], frames[1::2], strict=True), 35):
        pair = first["prefix"], second["prefix"]
        assert pair[0] != pair[1] and all(0 <= p < 1 << 32 and p % (1 << 25) == 0 for p in pair)
        prefixes[attempt] = pair
    check_health(queue[:queue.index(pending) + 1], rows, 69, first=35, prefixes=prefixes)
    wake = matching(rows, ELAPSED, attempt=67)[0]
    stack = matching(rows, "STACKVAS startup sleep resumed")[0]
    assert matching(rows, PENDING, attempt=67)[0]["now"] < stack["now"] < wake["now"]


def controls(queue, adr, rows):
    probes = [(RESPONSE, "physical", check_response, adr), (READ, "value", check_response, adr),
              ("ROM response descriptor selected", "cursor", check_response, adr),
              ("log queue client store verified", "offset", check_queue_clients, queue),
              ("log queue client mapping", "physical", check_queue_clients, queue),
              ("EEPROM acknowledgement request", "line", check_eeprom, None),
              ("STACKVAS startup sleep resumed", "deadline", check_stack, None),
              ("cold startup peer scheduled", "entry", check_stack, None),
              (PENDING, "deadline", check_retries, queue)]
    for event, field, check, prior in probes:
        i = next(i for i, row in enumerate(rows) if row["event"] == event)
        altered = rows.copy()
        altered[i] = dict(rows[i], **{field: rows[i][field] + 1})
        try:
            if prior is None:
                check(altered)
            else:
                check(prior, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} field {field}")


def verify(rows):
    queue, adr = load_rows(QUEUE), load_rows(ADR)
    check_response(adr, rows)
    check_queue_clients(queue, rows)
    check_eeprom(rows)
    check_stack(rows)
    check_retries(queue, rows)
    controls(queue, adr, rows)


if __name__ == "__main__":
    assert len(sys.argv) <= 2
    expected = load_rows(EXPECTED)
    observed = after_adr(Path(sys.argv[1])) if len(sys.argv) == 2 else expected
    verify(observed)
    assert observed == expected
    print(f"Verified {len(observed)} events through IPv6CfgMaint activation and HEALTH wait 69.")
