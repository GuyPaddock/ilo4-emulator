"""Bind the first successful scheduled client lookup to the published endpoint."""

import sys

from check_eeprom_queue_trace import BOUNDARY, COPY, LOOKUP
from check_ilo_call import EXPECTED as CALL, SEND
from check_ilo_endpoint import ENDPOINT, EXPECTED as PREVIOUS, SUBMIT
from check_peci_clients_trace import verify
from check_thermal_workers_trace import RESUME, SWITCH, Rows, load_rows, matching, ordered, single

EXPECTED = PREVIOUS.with_name("ilo-client.ndjson.gz")
RECEIVE = "iLOService semaphore receive"
REPLY = "local event reply"
ENTER = "provider callback entry"
RESTORE = "provider callback return"


def check(rows: Rows, previous: Rows, send: dict) -> None:
    endpoint = single(previous, ENDPOINT)
    queue = single(previous, SUBMIT)
    parent = endpoint["task"]
    first = single(rows, RECEIVE, task=parent, handle=59, ready=57)
    second = single(rows, RECEIVE, task=parent, handle=229, ready=queue["ready"])
    assert first["record"] != second["record"] and first["semaphore"] != second["semaphore"]
    wait = single(rows, SWITCH, task=parent, operation=56, state=21)
    boundary = single(rows, BOUNDARY)
    assert boundary == dict(previous[-1], state=21)
    copies = matching(rows, COPY)
    assert len(copies) == 4
    for request, reply in zip(copies[::2], copies[1::2], strict=True):
        assert request["task"] == reply["worker"] == send["task"]
        assert request["worker"] == reply["task"] == 0x23BCB000
        assert request["tx"] == reply["rx"] == send["request"]
        assert request["rx"] == reply["tx"] == 0x23BD6700
        assert (request["length"], request["advance"], reply["length"], reply["advance"]) == (20, 32, 280, 16)
    repeated = single(rows, SEND)
    assert repeated == send
    result = single(rows, REPLY, task=send["worker"], client=send["task"], request=send["request"],
                    receive=send["peer"], pointer=1, value=22)
    entries = matching(rows, ENTER)
    returns = matching(rows, RESTORE)
    assert len(entries) == len(returns) == 25
    callbacks = []
    for entry, restored in zip(entries, returns, strict=True):
        assert entry["task"] == restored["task"] and restored["operation"] == 168
        assert entry["saved_sp"] == restored["sp"] and entry["resume"] == restored["pc"]
        callbacks.extend((entry, restored))
    ordered(rows, *callbacks)
    client = single(rows, LOOKUP, partition=17, name="iLOService", task=0x2361E000, handle=118,
                    reference=0x2361B000, target=endpoint["endpoint"], response_word=0)
    resumed, stack, last = rows[-3:]
    assert resumed["event"] == RESUME and resumed["task"] == stack["task"] == client["task"]
    assert stack["event"] == "fan retry caller stack" and stack["pc"] == 0x1881864
    assert stack == original_stack and client["descriptor"] == missing["descriptor"]
    assert last is client and client["task"] != boundary["fan"]
    ordered(rows, first, second, wait, boundary, *copies, repeated, result, resumed, stack, client)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(PREVIOUS)
    retry = load_rows(EXPECTED.with_name("fan-retry.ndjson.gz"))
    missing = single(retry, LOOKUP, task=0x2361E000, name="iLOService", response_word=138)
    original_stack = single(retry, "fan retry caller stack", task=missing["task"], pc=0x1881864)
    sent = single(load_rows(CALL), SEND)
    controls = [(RECEIVE, "handle"), (BOUNDARY, "state"), (COPY, "rx"), (COPY, "length"), (SEND, "request"),
                (REPLY, "receive"), (ENTER, "saved_sp"), (RESTORE, "pc"), ("fan retry caller stack", "task")]
    verify(EXPECTED, "ILO_CLIENT", lambda rows: check(rows, previous, sent), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
