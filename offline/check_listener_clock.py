"""Compare the same runnable listener with frozen time and modeled clock interrupts."""

from collections import Counter
import sys

from check_console_workers import EXPECTED as PRIOR
from check_peci_clients_trace import verify
from check_task_monitor import COPY, POST, PUBLISHER, REPLY, RESUME, SWITCH
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

CLOCK = PRIOR.with_name("listener-clock.ndjson.gz")
BUDGET = PRIOR.with_name("listener-budget.ndjson.gz")
FROZEN = PRIOR.with_name("listener-frozen.ndjson.gz")
CLIENTS = (0x25EE1000, 0x25CD7000, 0x25763000)
LISTENER = 0x25748000
RTC = 0x2264B000
BLOCK = "partition 19 client blocked"
PAIR = "partition 19 queued receive"
VIEW = "queue mapping reference"
REF = "provider client reference"
OFFER = "provider event with endpoint transferred"
NETWORK = "listener NetworkService reference"
DELIVERY = "modeled yield clock delivery"
LIMIT = "listener frozen clock boundary"
REQUEST = "partition 40 filesystem request"
HANDOFF = "partition 40 filesystem header and path delivered"


def exchanges(rows: Rows) -> None:
    calls = matching(rows, COPY)
    waits = matching(rows, BLOCK)
    pairs = matching(rows, PAIR)
    post = matching(rows, POST)[0]
    assert len(calls) == 22 and len(waits) == 9 and len(pairs) == 6
    assert (post["task"], post["handle"], post["index"]) == (PUBLISHER, 122, 224)
    assert [(r["task"], r["depth"]) for r in waits] == list(zip(CLIENTS, range(3))) * 3
    for i, client in enumerate(CLIENTS * 3 + (LISTENER, LISTENER)):
        sent, reply = calls[2*i:2*i+2]
        assert sent["sender"] == reply["receiver"] == client
        assert sent["receiver"] == reply["sender"] == PUBLISHER
        assert sent["rx"] == reply["tx"] == post["record"]
        assert sent["tx"] == reply["rx"] and sent["reference"] == reply["reference"]
        for copy, length in ((sent, 16456), (reply, 1880)):
            assert copy["length"] == sum(copy["split"]) == 4 * copy["stores"] == length
            assert copy["endpoint"] == post["endpoint"] and copy["peer"] == post["retained"]
        if i < len(waits):
            wait = waits[i]
            assert wait["server"] == post["retained"] and wait["request"] == sent["tx"]
            if wait["depth"]:
                pair = pairs[i - 1 - i // 3]
                assert pair["request"] == sent["tx"] and pair["receive"] == sent["rx"]
                ordered(rows, wait, sent, pair, reply)
            else:
                ordered(rows, sent, wait, reply)
    single(rows, VIEW, task=0x25CC4000, handle=257, slot=0x25CD22C0, view=0x25B3D680, view_id=0x8F54)
    bindings = matching(rows, NETWORK)
    messages = [r for r in rows if r["event"] in ("NetworkService request delivered", "NetworkService reply delivered")]
    assert len(bindings) == 3 and len(messages) == 6
    for i, binding in enumerate(bindings):
        sent, reply = messages[2*i:2*i+2]
        assert binding == bindings[0] and binding["task"] == LISTENER and binding["handle"] == 223
        assert sent["sender"] == reply["receiver"] == LISTENER
        assert sent["receiver"] == reply["sender"] == 0x2250F000
        assert sent["tx"] == reply["rx"] and sent["rx"] == reply["tx"]
        assert sent["length"] == reply["length"] == 860 and sent["first"] == 316
        ordered(rows, binding, sent, reply)


def split_reply(rows: Rows) -> None:
    first, second = matching(rows, REF)
    assert first["handle"] == second["previous_total"] == 410 and first["object_link"] == LISTENER
    assert second["handle"] == second["new_total"] == 411 and second["object_link"] == 0x25CC4000
    offer = single(rows, OFFER, task=LISTENER, worker=0x240B1000, first=40, offset=152,
                   offered=225, acquired=412, previous_total=411, new_total=412, leaf=second["leaf"])
    assert first["reference"] + 64 == second["reference"] == offer["endpoint"] - 64
    result = single(rows, "provider client reply", task=offer["worker"], client=LISTENER, value=22,
                    request=offer["tx"], receive=offer["rx"], first=8, target=0x542FF8,
                    continuation=offer["continuation"])
    ordered(rows, first, second, offer, result)


def check(rows: Rows, mode: str) -> None:
    assert not any({"path", "sha256", "digest"} & r.keys() for r in rows)
    assert not matching(rows, "idle clock delivery")
    exchanges(rows)
    split_reply(rows)
    last = load_rows(PRIOR)[-1]
    ticks = matching(rows, DELIVERY)
    if mode == "frozen":
        assert not ticks and rows[-1] == dict(event=LIMIT, task=LISTENER, calls=256,
                                              counter=last["counter"], now=last["now"])
        assert rows[-258]["event"] == RESUME and rows[-258]["task"] == LISTENER
        replies = rows[-257:-1]
        assert all(r["event"] == REPLY and r["status"] == 0 for r in replies)
        assert Counter((r["handle"], r["operation"]) for r in replies) == {(1, 0): 1, (216, 90): 213, (6, 69): 42}
        return
    if mode == "budget":
        assert not ticks and not matching(rows, LIMIT)
        prefix = load_rows(FROZEN)[:-1]
        assert rows[:len(prefix)] == prefix
        switch = next(i for i, e in enumerate(rows[len(prefix):], len(prefix)) if e["event"] == SWITCH)
        assert rows[switch]["task"] == LISTENER and rows[switch]["next_task"] == 0x22D3F000
        replies = matching(rows[len(prefix)-256:switch], REPLY, partition=40)
        assert len(replies) == 305 and all(r["status"] == 0 for r in replies)
        assert sum(r["operation"] == 90 for r in replies) == 254
        assert sum(r["operation"] == 69 for r in replies) == 46
        last = rows[switch]
    else:
        assert len(ticks) == 4 and not matching(rows, LIMIT)
        index = rows.index(ticks[0])
        assert index == 1810 and rows[:index] == load_rows(FROZEN)[:index]
        for tick in ticks:
            assert tick["task"] == LISTENER and tick["index"] == 18 and tick["handle"] == 216
            assert tick["before"] == last["now"] < tick["deadline"] <= tick["now"]
            assert tick["deadline"] - tick["before"] == 4294
            assert tick["base"] == last["counter"] == tick["counter"] - 1
            i = next(i for i, r in enumerate(rows) if r is tick)
            switch = next(r for r in rows[i+1:] if r["event"] == SWITCH)
            assert (switch["task"], switch["handle"], switch["operation"], switch["next_task"]) == (LISTENER, 216, 90, RTC)
            resumed = next(r for r in rows[i+1:] if r["event"] == RESUME)
            assert resumed["task"] == RTC and resumed["entry"] == switch["pc"]
            last = tick
        assert last["now"] == 555905700248
    request = single(rows, REQUEST, task=LISTENER, command=12, descriptor=0x541ECC, reply_capacity=2048)
    assert rows[-1] is single(rows, HANDOFF, client=LISTENER, descriptor=request["descriptor"],
                              worker=0x22D3F000, header_bytes=72, path_bytes=0)
    ordered(rows, last, request, rows[-1])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) <= 3
    common = [(COPY, "stores"), (BLOCK, "depth"), (PAIR, "request"), (VIEW, "view_id"),
              (REF, "handle"), (OFFER, "first"), (NETWORK, "handle")]
    modes = {
        "frozen": (FROZEN, "LISTENER_FROZEN", [(LIMIT, "calls")]),
        "budget": (BUDGET, "LISTENER_BUDGET", [(HANDOFF, "descriptor"), (REPLY, "status")]),
        "tick": (CLOCK, "LISTENER_CLOCK", [(DELIVERY, "deadline"), (DELIVERY, "base"), (HANDOFF, "descriptor")]),
    }
    for mode in sys.argv[1:2] or modes:
        path, label, controls = modes[mode]
        verify(path, label, lambda rows: check(rows, mode), common + controls,
               sys.argv[2] if len(sys.argv) == 3 else None)
