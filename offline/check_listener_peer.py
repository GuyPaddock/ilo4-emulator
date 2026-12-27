"""Verify the lower-priority client and three paired NetworkService exchanges."""

import sys

from check_listener_workers import EXPECTED as WORKERS, RESUME, STOP, SWITCH
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, single

EXPECTED = WORKERS.with_name("listener-peer.ndjson.gz")
PEER, SERVER = 0x25753000, 0x2250F000
LOOKUP = "runtime resource lookup reply"
PAGE = "listener peer lookup continuation"
SEND = "NetworkService request delivered"
REPLY = "NetworkService reply delivered"


def check(rows: Rows) -> None:
    prior = load_rows(WORKERS)
    assert prior[-1]["event"] == STOP and prior[-1]["selected"] == PEER
    first, second = matching(prior, "listener NetworkService reference", handle=223)
    assert first == second
    endpoint = first["endpoint"]
    assert len(rows) == 44 and rows[0]["entry"] == 0x20324
    assert not any({"path", "digest", "sha256", "before", "after", "payload_hex", "reply_hex"} & r.keys() for r in rows)
    assert not any("clock delivery" in r["event"] for r in rows)
    page = single(rows, PAGE, task=PEER, local=0xB000, physical=0x25754000)
    service, queue = matching(rows, LOOKUP)
    assert rows[3] is page and rows[4] is service and rows[7] is queue
    assert service["task"] == queue["task"] == PEER and service["partition"] == queue["partition"] == 40
    assert (service["name"], service["response_word"], service["target"]) == ("NetworkService", 0, endpoint)
    assert (service["descriptor"], service["cursor"]) == (0xAF9C, 0xB094 + 16)
    assert (service["first_page"], service["second_page"]) == (0x25755000, page["physical"])
    assert (service["previous_total"], service["new_total"], service["handle"]) == (318, 319, 319)
    assert service["reference"] == service["leaf"] + (service["previous_total"] - 53) % 64 * 64
    assert (queue["name"], queue["response_word"]) == ("BB_VCOM_MSG_Q", 138)
    for i, lookup in ((5, service), (8, queue)):
        assert (rows[i]["handle"], rows[i]["operation"], rows[i]["status"], rows[i]["r3"]) == (
            5, 152, 0, lookup["descriptor"])

    calls = matching(rows, "initial task supervisor reply")
    peer_calls = [(169, 153), (5, 152), (182, 91), (5, 152)]
    server_calls = [(1, 185), (1, 185), (53, 178), (107, 106), (107, 66), (107, 59)]
    assert [(r["handle"], r["operation"]) for r in calls] == peer_calls + server_calls * 3
    assert all(r["status"] == 0 for r in calls)

    starts = matching(rows, RESUME)
    requests = matching(rows, SEND)
    replies = matching(rows, REPLY)
    switches = matching(rows, SWITCH)
    assert len(requests) == len(replies) == 3 and len(starts) == len(switches) == 6
    for i, (request, reply) in enumerate(zip(requests, replies)):
        outbound, inbound = switches[2*i:2*i+2]
        client, server = starts[2*i:2*i+2]
        assert rows[0 if not i else 8 + 12*i] is client and rows[11 + 12*i] is server
        assert rows[9 + 12*i] is request and rows[10 + 12*i] is outbound
        assert rows[16 + 12*i] is reply and rows[19 + 12*i] is inbound
        assert client["task"] == outbound["task"] == inbound["next_task"] == PEER
        assert server["task"] == inbound["task"] == outbound["next_task"] == SERVER
        assert (outbound["handle"], outbound["operation"], outbound["priority"]) == (319, 152, 10)
        assert (inbound["handle"], inbound["operation"], inbound["priority"]) == (1, 56, 127)
        assert inbound["pc"] == outbound["resume"] == 0x1780A28
        assert server["entry"] == outbound["pc"] == inbound["resume"]
        if i:
            assert client["entry"] == switches[2*i-1]["pc"]
        assert request["sender"] == reply["receiver"] == PEER
        assert request["receiver"] == reply["sender"] == SERVER
        assert request["tx"] == reply["rx"] == 0x2575F040
        assert request["rx"] == reply["tx"] == 0x2251DD40
        assert request["source"] == (0xB190 if i else 0xB178)
        assert reply["destination"] == request["source"] + 32
        assert request["destination"] == reply["source"] + 32 == 0x40E1C
        assert request["first"] == 316
        assert request["length"] == reply["length"] == reply["first"] == 860
        assert request["pages"] == reply["pages"] == 3


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [("initial task supervisor reply", "status"), (RESUME, "entry"), (PAGE, "physical"), (LOOKUP, "cursor"), (LOOKUP, "target"),
                (LOOKUP, "reference"), (SEND, "first"), (SEND, "rx"), (REPLY, "destination"),
                (REPLY, "tx"), (SWITCH, "next_task")]
    verify(EXPECTED, "LISTENER_PEER", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
