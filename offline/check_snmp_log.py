"""Check the SNMP service calls, log queue and elapsed time before the next fan retry."""

import sys

from check_fan_deadline import snmp_time
from check_network_client import CALL, CLOCK, EXPECTED as PRIOR, RESUME, SWITCH
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("snmp-log.ndjson.gz")
CLIENT, DISPATCH, WORKER = 0x24642000, 0x240A6000, 0x2408D000
LOGGER, EVENTS = 0x24630000, 0x240B1000
PAIR = "iLOService paired and queued receives"
COPY = "host transfer stores"
FILES = "svcsILO filesystem request"
DONE = "PJFS client reply completed"
SERVICE = "partition 19 service copy"
BOARD = "modeled peer board read"
OFFER = "provider event with endpoint transferred"
REFERENCE = "provider client reference"
QUEUE = "log queue client mapping"
STORE = "SNMP log queue store"
WAIT = "task queued on endpoint"
LOG = "LogService request delivered"


def check_config(rows: Rows) -> None:
    sent, reply = matching(rows, COPY)
    pair = single(rows, PAIR)
    assert (pair["task"], pair["selected"]) == (DISPATCH, WORKER)
    assert pair["paired"] == sent["rx"] == reply["tx"] == 0x240BB380
    assert pair["client"] == sent["tx"] == reply["rx"] == 0x242EF300
    assert sent["sender"] == reply["receiver"] == CLIENT
    assert sent["receiver"] == reply["sender"] == DISPATCH
    assert sent["count"] == reply["count"] == 268
    calls = matching(rows, FILES)
    assert [(r["command"], r["descriptor"], r["reply_capacity"]) for r in calls] == [
        (8, 941192, 0), (12, 941156, 18), (9, 941216, 0)]
    assert all(r["task"] == WORKER for r in calls)
    completions = matching(rows, DONE, task=WORKER)
    assert [(r["status"], r["second_bytes"]) for r in completions] == [(0, 0), (0, 18), (0, 0)]
    assert completions[1]["matches_configuration"] is True
    wait = single(rows, "second iLOService worker waiting", task=WORKER)
    assert wait["handle"] == 233 and wait["selected"] == DISPATCH
    request, response = matching(rows, SERVICE)
    assert request["sender"] == response["receiver"] == CLIENT
    assert request["receiver"] == response["sender"] == 0x23844000
    assert request["tx"] == response["rx"] == sent["tx"] and request["rx"] == response["tx"]
    for row, size in ((request, 16456), (response, 1880)):
        assert row["stores"] * 4 == row["length"] == sum(row["split"]) == size
    first = single(rows, BOARD, task=0x23844000)
    assert (first["pc"], first["physical"], first["size"]) == (0x15E68, 0xD1000000, 1)
    board = single(rows, BOARD, task=CLIENT)
    assert (board["pc"], board["physical"], board["size"]) == (0xB3668, 0xC000000C, 2)
    sequence = [row for group in zip(calls, completions, strict=True) for row in group]
    ordered(rows, sent, pair, *sequence, wait, reply, request, response, board)


def check_log(rows: Rows) -> None:
    offer, ref = single(rows, OFFER), single(rows, REFERENCE)
    assert offer["worker"] == ref["worker"] == EVENTS and offer["task"] == ref["task"] == LOGGER
    assert offer["offered"] == 163 and offer["acquired"] == ref["handle"] == 414
    assert offer["endpoint"] == ref["reference"]
    sends = matching(rows, "provider client send")
    replies = matching(rows, "provider client reply")
    for send, reply in zip(sends, replies, strict=True):
        assert send["name"] == "iLOEvents" and send["task"] == reply["client"] == LOGGER
        assert send["request"] == reply["request"] == offer["tx"] == ref["tx"]
        assert send["peer"] == reply["receive"] == offer["rx"] == ref["rx"]
    call, result = single(rows, LOG), single(rows, "LogService reply delivered")
    assert call["sender"] == result["receiver"] == LOGGER and call["receiver"] == result["sender"] == 0x240AC000
    assert call["tx"] == result["rx"] and call["rx"] == result["tx"]
    assert call["length"] == result["length"] == 280
    queue = single(rows, QUEUE)
    assert (queue["task"], queue["name"], queue["handles"]) == (LOGGER, "lcq_snmp", [278, 281, 282])
    assert (queue["first_handle"], queue["ready"], queue["local"], queue["physical"]) == (165, 167, 0xE000, 0x24096000)
    stores = matching(rows, STORE)
    assert [(s["pc"], s["offset"]) for s in stores] == [(0x1782F44, 32), (0x1C32F70, 4), (0x1C33D10, 56)]
    wait = single(rows, WAIT)
    assert wait["task"] == LOGGER and wait["handle"] == 169 and wait["selected"] == 0x25753000
    assert wait["endpoint"] == ref["object_link"] and wait["peer"] == ref["record"]
    ordered(rows, offer, sends[0], replies[0], call, result, queue, *stores, ref, sends[1], replies[1], wait)


def check(rows: Rows) -> None:
    prior = load_rows(PRIOR)
    assert len(rows) == 1545 and rows[0]["event"] == RESUME
    assert rows[0]["task"] == prior[-2]["next_task"] == CLIENT and rows[0]["entry"] == prior[-2]["pc"]
    timer = load_rows(PRIOR.with_name("beacon-retry.ndjson.gz"))[-1]
    snmp_time(rows, timer, matching(prior, CLOCK)[-1]["now"])
    calls = matching(rows, CALL)
    assert [i for i, r in enumerate(calls) if "extra_budget" in r] == [19]
    assert calls[-1]["continuation"] == 0x19D93F0 and calls[-1]["extra_budget"] == 40000000
    assert [r["handle"] for r in matching(rows, SWITCH, task=0x25753000, operation=90)] == [182, 182]
    check_config(rows)
    check_log(rows)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESUME, "entry"), (PAIR, "selected"), (COPY, "tx"), (FILES, "descriptor"),
                (DONE, "status"), (SERVICE, "stores"), (BOARD, "pc"), (OFFER, "acquired"),
                (REFERENCE, "reference"), (LOG, "rx"), (QUEUE, "physical"), (STORE, "offset"),
                (WAIT, "peer"), (CLOCK, "target"), (CALL, "handle")]
    verify(EXPECTED, "SNMP_LOG", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
