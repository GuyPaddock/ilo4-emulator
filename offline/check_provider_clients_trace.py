"""Cross-check the two provider queues across the first external event reply."""

import gzip
import json
from pathlib import Path


def check_clients(previous, rows):
    bindings = {r["task"]: r for r in previous if r["event"] == "client bound to queued provider receive"}
    initial = previous[-4]
    assert initial["event"] == "provider event with endpoint transferred"
    first = initial["task"]
    pending = {first: initial["tx"]}
    paired = {initial["rx"]: first}
    event_clients, aliases, replies, references = [], [], [], []
    children = {}
    dispatches = 0
    active = None
    log_binding = None
    for index, row in enumerate(rows):
        event = row["event"]
        if event == "partition resumed with verified initial mapping":
            active = row["task"]
            dispatches += 1
        elif event == "provider client send":
            task = row["task"]
            b = bindings[task]
            assert task == active and task not in pending
            assert (row["name"], row["original"], row["server"], row["worker"]) == (
                b["name"], b["handle"], b["server"], b["worker"])
            switch = rows[index - 1]
            assert switch["event"] == "native task switch" and switch["task"] == task
            assert (switch["operation"], switch["handle"], switch["state"]) == (152, row["handle"], 21)
            if row["handle"] != row["original"]:
                aliases.append(task)
            if row["name"] == "iLOEvents":
                event_clients.append(task)
                assert row["depth"] == len(event_clients) and row["peer"] == 127
            else:
                assert row["name"] == "TM_SVC" and row["depth"] == 0 and row["peer"] == b["receive"]
                assert paired[row["peer"]] == task
            pending[task] = row["request"]
        elif event in ("provider client reference", "provider event with endpoint transferred"):
            task = row["task"]
            b = bindings[task]
            assert (row["service"], row["worker"], row["rx"]) == (b["server"], b["worker"], b["receive"])
            assert row["rx"] not in paired
            paired[row["rx"]] = task
            if b["name"] == "iLOEvents":
                assert row["tx"] == pending[task] and active == b["worker"]
                repost = rows[index + 1]
                assert (repost["operation"], repost["status"], repost["handle"]) == (59, 0, b["request_handle"])
            else:
                assert active == task and rows[index + 2]["request"] == row["tx"]
            if event == "provider client reference":
                references.append((row["kind"], row["handle"], row["object_link"]))
            else:
                assert row["length"] == 40 and row["acquired"] == 209
        elif event == "provider client reply":
            task = row["client"]
            b = bindings[task]
            assert row["task"] == active == b["worker"]
            assert paired.pop(row["receive"]) == task and pending.pop(task) == row["request"]
            completion = rows[index + 1]
            assert (completion["operation"], completion["status"], completion["handle"]) == (66, 0, b["request_handle"])
            replies.append((task, row["value"]))
        elif event == "svcsHost child activated":
            assert row["parent"] == active and row["entry"] and row["entry"] % 4 == 0
            children[row["name"]] = row["child"]
        elif event == "romfuncs queue registration reply":
            assert active == row["task"] == children["romfuncs_service"] and row["response_word"] == 0
        elif event == "runtime resource lookup reply" and row["name"] == "BLACKBOX":
            assert active == first == row["task"] and first not in pending and row["response_word"] == 0
            log_binding = row["handle"]

    monitor, = [t for t, b in bindings.items() if b["name"] == "TM_SVC"]
    assert dispatches == 40 and len(event_clients) == 19 and len(set(aliases)) == 4
    assert set(event_clients) | {first, monitor} == set(bindings)
    assert replies == [(first, 22), (monitor, 0), (event_clients[0], 22), (monitor, 0)]
    assert [(k, h) for k, h, _ in references] == [(6, 206), (2, 207), (6, 208)]
    assert references[-1][2] == children["romfuncs_service"]
    assert set(children) == {"romfuncs_service", "uid", "uid_events"}
    assert set(pending) == set(event_clients[1:]) and paired == {initial["rx"]: event_clients[1]}
    switch, delivery, clocks = rows[-3:]
    assert switch["task"] == active == first == delivery["task"] and switch["state"] == 21
    assert switch["handle"] == delivery["handle"] == log_binding == 60 and switch["operation"] == 152
    assert delivery["event"] == "resumed client BLACKBOX delivery" and delivery["length"] == 4164
    assert clocks["event"] == previous[-1]["event"] == "pending EEPROM clocks"
    for key in ("client", "worker", "ticker", "tick_deadline", "health_deadline", "i2c_deadline"):
        assert clocks[key] == previous[-1][key]
    assert clocks["counter"] > previous[-1]["counter"]
    assert clocks["standard"] < clocks["health_deadline"] < clocks["i2c_deadline"]


def captured():
    directory = Path(__file__).resolve().parents[1] / "evidence" / "lifecycle"
    for checkpoint in ("receive", "clients"):
        with gzip.open(directory / f"health-provider-{checkpoint}.ndjson.gz", "rt") as stream:
            yield [json.loads(line) for line in stream]


if __name__ == "__main__":
    check_clients(*captured())
    print("Checked 40 dispatches, 19 queued event clients, four replies and a resumed BLACKBOX delivery.")
