"""Verify the syslog continuation using only the archived event streams."""

import gzip
import json
from pathlib import Path


RESUME = "partition resumed with verified initial mapping"


def select(rows, name):
    return [r for r in rows if r["event"] == name]


def check_registration(previous, rows):
    first = rows[0]
    assert first["task"] == previous[-4]["selected"] and first["partition"] == 37
    assert first["entry"] == previous[-5]["pc"]
    setup = rows[:rows.index(select(rows, RESUME)[1])]
    region, = select(setup, "private RAM region mapped")
    store, = select(setup, "first region store")
    done, = select(setup, "first region store completed")
    assert region["page"] == first["prefix"] + 0xb000
    assert region["physical"] == done["physical"]
    assert store["address"] == region["page"] + 44 and store["size"] == 4
    sent, = select(setup, "service queue registration submitted")
    reply, = select(setup, "service queue registration reply")
    assert sent["name"] == reply["name"] == "rsyslog_svc_queue"
    assert sent["task"] == reply["task"] == first["task"]
    assert reply["cursor"] == sent["descriptor"] + 64 and reply["response_word"] == 0
    assert reply["selected"] == rows[len(setup)]["task"]
    returns = select(setup[:setup.index(sent)], "initial task supervisor reply")
    assert [(r["operation"], r["r3"]) for r in returns
            if r["operation"] in (19, 21, 93, 85) and r["status"] == 0] == [
                (19, sent["source"]), (21, sent["source"]), (93, sent["mutex"]), (85, sent["ready"])]
    assert len({sent["source"], sent["mutex"], sent["ready"]}) == 3
    service, = select(rows, "rsyslog_svc registration reply")
    assert service["task"] == first["task"] and (service["transferred"], service["response_word"]) == (1, 0)


def check_filesystem(previous, rows):
    tree = previous[-2]
    assert tree["event"] == "PJFS pending tree checked"
    pending = set(tree["waiting"])
    outstanding = tree["paired"]
    clients = {r["request"]: r["client"] for r in previous
               if r["event"] == "PJFS client queued behind active transfer" and r["request"] in pending}
    assert set(clients) == pending
    replies = []
    active = None
    for r in rows:
        event = r["event"]
        if event == RESUME:
            active = r["task"]
        elif event == "PJFS awaiting worker repost":
            assert r["worker"] == tree["worker"] and not (outstanding or r["paired"])
            assert r["client"] == active and r["request"] not in pending
            clients[r["request"]] = active
            pending.add(r["request"])
            assert sorted(pending) == r["waiting"]
        elif event == "PJFS repost read queued client descriptor":
            assert outstanding is None and active == r["worker"] == tree["worker"]
            outstanding = r["request"]
            pending.remove(outstanding)
            assert clients[outstanding] == r["client"]
        elif event == "PJFS client reply completed":
            assert active == tree["worker"] == r["worker"] and outstanding
            if not replies:
                clients[outstanding] = r["task"]
            assert clients[outstanding] == r["task"] and (r["status"], r["first_bytes"]) == (0, 16)
            replies.append(r["second_bytes"])
            outstanding = None
    assert replies == [0, 128, 28, 28, 0] and not outstanding and pending == set(tree["waiting"])


def check_events(previous, rows):
    snapshot = previous[-3]
    receive = snapshot["receive"]
    active = snapshot["request"]
    depth = snapshot["waiting"]
    paired = []
    for r in rows:
        event = r["event"]
        if event == "provider client send" and r["name"] == "iLOEvents":
            depth += 1
            assert r["depth"] == depth and r["worker"] == snapshot["worker"]
        elif event == "provider client reply" and r["receive"] == receive:
            assert r["task"] == snapshot["worker"] and r["request"] == active
            paired.append(r["client"])
            active = 0
        elif event == "provider event with endpoint transferred" or (event == "provider client reference" and r["rx"] == receive):
            assert not active and r["rx"] == receive
            depth -= 1
            active = r["tx"]
        elif event == "single descriptor event transfer":
            assert not active and r["receive"] == receive and r["task"] == snapshot["worker"]
            assert (r["count"], r["saved_r0"]) == (40, 58)
            depth -= 1
        elif event == "event backlog checked":
            assert r["request"] == active and r["waiting"] == depth
            assert bool(active) == bool(r["client"])
    assert len(paired) == 3 and paired[0] == snapshot["client"] and depth == 11 and active
    short, = select(rows, "single descriptor event transfer")
    retry = select(rows, "provider client send")[-1]
    assert rows.index(short) < rows.index(retry)
    assert retry["task"] == short["client"] and retry["request"] == short["request"]


def check_usb(rows):
    peers = {r["name"]: r for r in select(rows, "cold startup peer scheduled")}
    notices = select(rows, "native USB startup notice delivered")
    assert len(notices) == 3 and all(r["handler"] == peers["AspaceErrorHandler"]["task"]
                                      and r["words"] == 24 for r in notices)
    ep, irq = select(rows, "USB child selected")
    for child, name, priority in ((ep, "USB EP0", 135), (irq, "USB Interrupt", 199)):
        task = peers[name]
        assert task["task"] == child["child"] and task["handle"] == child["handle"]
        assert task["entry"] == child["entry"] and child["priority"] == priority
        run = rows[rows.index(child) + 1]
        assert run["event"] == RESUME and run["task"] == child["child"] and run["entry"] == child["entry"]
    assert [r["task"] for r in select(rows, "native semaphore wait on unowned object")] == [
        peers["USB Main"]["task"], ep["child"]]
    store, = select(rows, "USB register store pending")
    assert store == rows[-2] and store["task"] == irq["child"]
    assert store["pc"] == 0x1a5e8 and store["local"] == 0x1f13004 and store["pte"] == 0xc0010ff2
    assert (store["physical"], store["size"], store["value"]) == (0xc0010004, 4, 511)


def check_syslog(previous, rows):
    assert len(rows) == 945 and len(select(rows, RESUME)) == 101
    check_registration(previous, rows)
    check_filesystem(previous, rows)
    check_events(previous, rows)
    check_usb(rows)
    before, after = previous[-1], rows[-1]
    assert before["event"] == after["event"] == "pending EEPROM clocks"
    for key in ("client", "worker", "ticker", "tick_deadline", "i2c_deadline", "health_deadline"):
        assert after[key] == before[key]
    assert before["high_res"] < after["high_res"] < after["health_deadline"] < after["i2c_deadline"]
    assert after["counter"] - before["counter"] == 9996
    print("Verified 101 dispatches through rsyslog, five PJFS replies and a pending USB store.")


def captured():
    directory = Path(__file__).resolve().parents[1] / "evidence" / "lifecycle"
    for checkpoint in ("queue", "syslog"):
        with gzip.open(directory / f"health-provider-{checkpoint}.ndjson.gz", "rt") as stream:
            yield [json.loads(line) for line in stream]


if __name__ == "__main__":
    check_syslog(*captured())
