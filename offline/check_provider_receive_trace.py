"""Check live provider receive records against earlier per-task supervisor results."""


def last_posts(rows, task):
    """Return the most recent successful post per handle for this dispatched task."""
    active = None
    posted = {}
    for row in rows:
        if row["event"] == "partition resumed with verified initial mapping":
            active = row["task"]
        elif active == task and row["event"] == "initial task supervisor reply" and row["status"] == 0:
            assert row["partition"] == 25
            handle = row["handle"]
            if row["operation"] == 59:
                posted[handle] = row["r3"]
            elif row["operation"] in (64, 66):
                posted.pop(handle, None)
            elif row["operation"] == 63:
                posted.pop(row["r3"], None)
    return posted


def matching(rows, event, **fields):
    return [r for r in rows if r["event"] == event and all(r.get(k) == v for k, v in fields.items())]


def check_receives(prefix, rows):
    """Cross-check the new dispatches against the previous worker and endpoint identities."""
    workers = {r["name"]: r["child"] for r in matching(prefix, "provider activation request")}
    events, monitor, logger = (workers[k] for k in ("EventServiceTask", "tmon_service", "kbbx"))
    provider = prefix[0]["task"]
    earlier = matching(prefix, "native iLOEvents send")[-1]
    assert earlier["receiver"] == events
    assert last_posts(prefix, events) == {110: 108}
    assert last_posts(prefix, monitor) == {107: 105}
    first, second = matching(rows, "provider wait after earlier receive")
    assert first["task"] == second["task"] == events and first["handles"] == second["handles"] == [90, 110, 180]
    switch = rows[rows.index(first) - 1]
    assert switch["event"] == "native task switch" and switch["task"] == events
    assert (switch["state"], switch["operation"], switch["handle"]) == (21, 56, 1)
    idle_index = next(i for i, r in enumerate(rows) if r is second)
    idle = rows[idle_index + 1]
    assert idle["event"] == "idle clock delivery" and idle["task"] == events and idle["operation"] == 56
    assert last_posts(rows[:idle_index], events) == {110: 108}
    assert len(matching(rows, "provider BLACKBOX delivery", task=logger, length=4164)) == 197

    # The same slots are reused. Match each exchange within its own time interval.
    starts = [i for i, row in enumerate(rows) if row["event"] == "nested event delivery"]
    assert len(starts) == 6 and rows.index(first) < starts[0] < starts[-1] < idle_index
    for index, (start, end) in enumerate(zip(starts, starts[1:] + [idle_index])):
        block = rows[start:end]
        send = block[0]
        reply, = matching(block, "nested event reply")
        ready, = matching(block, "log sender ready behind peer" if not index else "original log sender selected")
        reuse, = matching(block, "log sender paired again")
        assert send["receiver"] == reply["task"] == events
        assert send["task"] == reply["receiver"] == ready["worker"] == reuse["worker"] == earlier["task"]
        assert send["rx"] == reply["tx"] == earlier["paired"] and send["tx"] == reply["rx"]
        assert send["log"] == reply["log"] == ready["request"] == reuse["request"]
        assert send["peer"] == reply["peer"] == ready["receive"] == reuse["receive"]
        assert ready["task"] == reuse["task"] == logger
        assert (send["value"], reply["value"]) == (40, 22)
        assert block.index(reply) < block.index(ready) < block.index(reuse)
        resumes = matching(block[block.index(ready) + 1:block.index(reuse)], "partition resumed with verified initial mapping")
        assert [r["task"] for r in resumes] == ([logger] if index else [ready["selected"], logger])
        assert resumes[-1]["entry"] == ready["resume"] == 0x1780A28
        if not index:
            assert resumes[0]["partition"] == 6 and ready["selected"] != logger

    previous, = matching(prefix, "provider endpoint wait", task=provider)
    before, after = matching(rows, "provider endpoint queued at HEALTH deadline", task=provider)
    assert previous["endpoint"] == before["endpoint"] == after["endpoint"]
    assert previous["handle"] == before["handle"] == after["handle"] == 186
    assert before["request"] == after["request"] != 0
    assert after["deadline"] - before["deadline"] == 1 << 29
    one, two = matching(rows, "runtime resource lookup reply", name="iLOService", partition=8)
    assert one["task"] == two["task"] and one["response_word"] == two["response_word"] == 138
    assert rows.index(before) < rows.index(one) < rows.index(after)
    assert next(i for i, r in enumerate(rows) if r is two) > rows.index(after)
    assert prefix[-1]["health_deadline"] == before["deadline"]
    sample = rows[-1]
    assert sample["event"] == "pending EEPROM clocks"
    assert sample["i2c_deadline"] == prefix[-1]["i2c_deadline"] > sample["health_deadline"]
    assert sample["health_deadline"] - after["deadline"] == 1 << 29
    assert sample["high_res"] == after["deadline"]

    bindings = matching(rows, "client bound to queued provider receive")
    assert len(bindings) == len({r["task"] for r in bindings}) == 21
    assert sum(r["name"] == "iLOEvents" for r in bindings) == 20
    for bound in bindings:
        lookup, = matching(rows, "runtime resource lookup reply", task=bound["task"], name=bound["name"])
        assert lookup["response_word"] == 0 and lookup["target"] == bound["endpoint"]
        assert lookup["handle"] == bound["handle"] and rows.index(lookup) < rows.index(bound)
        if bound["name"] == "iLOEvents":
            assert (bound["worker"], bound["request_handle"]) == (events, 110)
            assert (bound["endpoint"], bound["server"], bound["receive"]) == (
                earlier["endpoint"], earlier["server"], earlier["paired"])
        else:
            assert bound["name"] == "TM_SVC" and (bound["worker"], bound["request_handle"]) == (monitor, 107)
            assert bound["receive"] != earlier["paired"] and bound["server"] != earlier["server"]

    client, offer, switched, sent = rows[-5:-1]
    assert client["event"] == "partition resumed with verified initial mapping" and client["partition"] == 43
    assert offer["event"] == "provider event with endpoint transferred"
    assert switched["event"] == "native task switch" and sent["event"] == "native iLOEvents send"
    assert offer["task"] == client["task"] == switched["task"] == sent["task"] == bindings[0]["task"]
    assert sent["handle"] == switched["handle"] == bindings[0]["handle"]
    assert sent["receiver"] == offer["worker"] == events and switched["state"] == 21
    assert sent["server"] == offer["service"] == earlier["server"]
    assert sent["sender"] == offer["tx"] and sent["paired"] == offer["rx"] == earlier["paired"]
    assert (offer["offered"], offer["acquired"], offer["length"]) == (55, 205, 40)
    assert len({offer[k] for k in ("tx", "rx", "sender_slot", "endpoint", "peer", "service")}) == 6
    print("Verified both provider receives, six nested replies, two further HEALTH retries and 21 client bindings.")
