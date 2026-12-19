"""Relate observed queue checks to the earlier event sends and reply identities."""

import gzip
import json
from pathlib import Path


def check_queue(previous, rows):
    sends = [r for r in previous if r["event"] == "provider client send" and r["name"] == "iLOEvents"]
    assert len(sends) == 19
    worker, = {r["worker"] for r in sends}
    requests = {r["request"]: r["task"] for r in sends}
    for r in previous:
        if r["event"] == "provider client reply" and r["task"] == worker and r["request"] in requests:
            assert requests.pop(r["request"]) == r["client"]
    assert len(requests) == 18
    offer, = [r for r in previous if r["event"] == "provider event with endpoint transferred"]
    assert requests[offer["tx"]] == offer["task"]
    receive, paired = offer["rx"], offer["tx"]
    assert rows[0]["event"] == "event backlog checked"
    checks = 0
    event_replies = 0
    monitor = None
    monitor_calls = 0
    sent = 0
    delivered = previous[-2]
    assert delivered["event"] == "resumed client BLACKBOX delivery"
    replies = []
    active = None
    dispatches = 0
    for r in rows:
        event = r["event"]
        if event == "partition resumed with verified initial mapping":
            dispatches += 1
            active = r["task"]
        elif event == "resumed client BLACKBOX delivery":
            assert delivered is None and active == r["task"] == previous[-2]["task"]
            delivered = r
        elif event == "resumed client BLACKBOX reply":
            assert delivered and r["task"] == delivered["task"]
            assert active == r["worker"] == delivered["worker"]
            replies.append(r["count"])
            delivered = None
        elif event == "provider client send" and r["name"] == "TM_SVC":
            assert monitor is None and r["request"] not in requests
            assert r["worker"] != worker and r["task"] == active and not r["depth"]
            monitor = r
        elif event == "provider client reply" and r["task"] != worker:
            assert monitor and r["client"] == monitor["task"] and r["request"] == monitor["request"]
            assert r["receive"] == monitor["peer"] and r["task"] == active == monitor["worker"]
            assert r["value"] == 0
            monitor = None
            monitor_calls += 1
        elif event == "provider client send" and r["name"] == "iLOEvents":
            assert r["task"] == active and r["peer"] == 127 and paired
            assert r["depth"] == len(requests)
            sent += 1
            assert r["worker"] == worker and r["request"] not in requests
            requests[r["request"]] = r["task"]
        elif event == "provider client reply" and r["task"] == worker:
            assert active == worker and r["value"] == 22
            event_replies += 1
            assert r["receive"] == receive and paired == r["request"]
            assert requests.pop(paired) == r["client"]
            paired = 0
        elif event in ("provider client reference", "provider event with endpoint transferred") and r["worker"] == worker:
            assert not paired and r["rx"] == receive and requests[r["tx"]] == r["task"]
            paired = r["tx"]
        elif event == "event backlog checked":
            assert r["worker"] == worker and r["receive"] == receive
            assert r["request"] == paired and r["client"] == requests.get(paired, 0)
            assert r["waiting"] == len(requests) - bool(paired)
            checks += 1
    assert checks == 17 and len(requests) == 14 and paired in requests
    assert dispatches == 137 and (sent, event_replies, monitor_calls) == (5, 9, 2)
    assert replies == [8, 4, 4] and delivered is None and monitor is None
    check_services(previous, rows)


def check_services(previous, rows):
    def select(label):
        return [r for r in rows if r["event"] == label]

    children = {r["name"]: r["child"] for r in previous if r["event"] == "svcsHost child activated"}
    busy = select("client bound to busy provider receive")
    assert [r["task"] for r in busy] == [children["uid"], children["uid_events"]]
    store, = select("modeled UID register store")
    assert store["task"] == children["uid"] and store["before"] == store["value"] == 0
    assert store["address"] == 0xD1000005
    link, = select("romfuncs registration reply")
    assert link["task"] == children["romfuncs_service"] and link["response_word"] == 0
    send, reply = select("native single-page service copy")
    assert (send["length"], send["reply"], reply["length"], reply["reply"]) == (292, 0, 152, 1)
    for a, b in (("tx", "rx"), ("rx", "tx"), ("task", "worker"), ("worker", "task")):
        assert send[a] == reply[b]

    samples = select("idle xeplat receive checked")
    assert [r["changed"] for r in samples] == [221, 0, 0]
    for sample, request, response, post in zip(samples, select("xeplat received request"),
            select("xeplat native platform reply copied"), select("xeplat rearmed receive without pending request"),
            strict=True):
        assert sample["worker"] == response["worker"] == post["task"]
        assert sample["receive"] == request["receiver"] == response["receiver"] == post["receiver"]
        assert request["task"] == response["task"] and request["request"] == response["request"]
        assert len(bytes.fromhex(response["reply_hex"])) == 40 and not request["queue_depth"]
        assert (sample["before"] == sample["after"]) == (sample["changed"] == 0)

    # The first queued sender later replaces its predecessor as the paired sender.
    first, second, third, fourth, final = select("PJFS pending tree checked")
    assert first["paired"] == second["request"] and second["paired"] == first["request"]
    assert first["waiting"] == [first["request"]]
    assert final == fourth
    waiting = []
    for tree in (second, third, fourth):
        assert tree["paired"] == first["request"]
        waiting.append(tree["request"])
        assert sorted(waiting) == tree["waiting"]
    for tree, label in zip((third, fourth), ("dvi", "bmc"), strict=True):
        query, = select(label + " filesystem request")
        assert query["task"] == tree["client"] and query["path"] == "i:/vol0/cfg" and query["command"] == 18
    assert [r["second_bytes"] for r in select("PJFS client reply completed")] == [28, 0, 28, 0, 0, 128]
    wait, = select("native semaphore wait on unowned object")
    last = select("native task switch")[-1]
    assert wait["task"] == last["task"] and last["next_task"] == wait["selected"]
    assert (last["operation"], last["handle"], last["state"]) == (153, wait["handle"], 21)
    before = previous[-1]
    for sample in select("pending EEPROM clocks"):
        for key in ("client", "worker", "ticker", "tick_deadline", "i2c_deadline", "health_deadline"):
            assert sample[key] == before[key]
        assert sample["counter"] >= before["counter"]
        assert sample["high_res"] < sample["health_deadline"] < sample["i2c_deadline"]
        before = sample
    assert before == rows[-1] and before["counter"] - previous[-1]["counter"] == 7445
    print("Verified 137 dispatches, nine event replies, two monitor replies and three queued PJFS clients.")


def captured():
    directory = Path(__file__).resolve().parents[1] / "evidence" / "lifecycle"
    for checkpoint in ("clients", "queue"):
        with gzip.open(directory / f"health-provider-{checkpoint}.ndjson.gz", "rt") as stream:
            yield [json.loads(line) for line in stream]


if __name__ == "__main__":
    check_queue(*captured())
