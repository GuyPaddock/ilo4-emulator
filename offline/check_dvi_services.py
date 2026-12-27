"""Match DVI directory transfers, blocked sends and clocks against the rearmed fan timer."""

import sys

from check_fan_deadline import pending_wait, rearmed_wait
from check_fan_rearm import DVI, EXPECTED as PRIOR, LOOKUP, OFFER, REPLY
from check_peci_clients_trace import RESUME, SWITCH, verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("dvi-services.ndjson.gz")
NET = 0x22495000
ENGINE = 0x2247C000
LOG = "DVI BLACKBOX delivery"
RETURN = "resumed client BLACKBOX reply"
ENDPOINT = "DVI endpoint offer"
DIRECTORY = "DVI directory endpoint"
VIEW = "DVI service queue view"
PAGE = "native InetServer request page"
BUFFER = "DVI InetServer buffer"
BLOCKED = "DVI InetServer send blocked"
CLOCK = "idle clock delivery"


def check_registration(rows: Rows, name: str, command: str, tag: int, index: int, offered: int, retained: int) -> dict:
    allocated = single(rows, "initial task supervisor reply", partition=1, operation=58, status=0,
                       r3=min(offered, retained))
    offer = single(rows, ENDPOINT, task=DVI, name=name, command=command, offered=offered, retained=retained)
    sent = single(rows, name + " registration submitted", task=DVI, handle=5, operation=152)
    copied = single(rows[rows.index(sent):rows.index(sent) + 3], "manager received sender payload",
                    size=len(f"{command} name={name}") + 1, pc=0x200A7558)
    entry = single(rows, DIRECTORY, name=name, task=DVI, index=index, tag=tag,
                   released=offer["slot"], server=offer["server"])
    assert len({entry["endpoint"], entry["released"], entry["server"]}) == 3
    reply = single(rows, name + " registration reply", task=DVI, response_word=0,
                   transferred=1, cursor=sent["descriptor"] + 32)
    ordered(rows, allocated, offer, sent, copied, entry, reply)
    return reply


def check_services(rows: Rows) -> None:
    lookup = single(rows, LOOKUP, task=DVI, name="BLACKBOX", handle=169, response_word=0)
    sends = matching(rows, LOG)
    replies = matching(rows, RETURN, task=DVI)
    assert len(sends) == len(replies) == 9
    previous = lookup
    for i, (sent, reply) in enumerate(zip(sends, replies, strict=True)):
        assert (sent["task"], sent["handle"], sent["length"]) == (DVI, 169, 4164)
        assert all(sent[k] == reply[k] for k in ("worker", "request", "receive"))
        assert reply["count"] == (8 if i == 0 else 4)
        ordered(rows, previous, sent, reply)
        previous = reply
    first = check_registration(rows, "IRC_CLIPBOARD_TX", "register", 130, 221, 186, 187)
    view = single(rows, VIEW, task=DVI, source=199, reference=260)
    store = single(rows, "first region store", address=view["page"] + 140, value=0, size=4)
    done = single(rows, "first region store completed", pc=0x1782B9C, physical=view["physical"])
    queue = single(rows, OFFER, task=DVI, name="vcom_dvi_svc_queue", source=view["source"], mutex=200, ready=201)
    published = single(rows, REPLY, task=DVI, name=queue["name"], response_word=0, cursor=queue["descriptor"] + 64)
    last = check_registration(rows, "vcom_dvi_svc", "reglink", 131, 223, 207, 206)
    ordered(rows, previous, first, view, store, done, queue, published, last)


def check_network(rows: Rows) -> None:
    pages = matching(rows, PAGE, task=NET)
    results = matching(rows, "native InetServer transfer unpaired", task=NET, handle=146)
    assert (len(pages), len(results)) == (13, 12)
    pending = single(rows, BLOCKED, task=NET, handle=146, cursor=0x6CEC)
    for page in pages:
        assert (page["request"], page["receive"], page["server"]) == (
            pending["request"], pending["receiver"], pending["server"])
    for i, result in enumerate(results):
        assert result["server"] == pending["server"]
        ordered(rows, pages[i], result, pages[i + 1])
    buffer = single(rows, BUFFER, task=NET, request=pending["request"], length=28, local=0x60384)
    switch = single(rows, SWITCH, task=NET, next_task=ENGINE, state=21, handle=146, operation=152)
    lookup = single(rows, LOOKUP, task=ENGINE, name="webconfig", response_word=138)
    wait = single(rows, "native peer timer wait", task=ENGINE, handle=208, remaining_q32=1 << 29)
    ordered(rows, pages[10], buffer, results[10], pages[-1], pending, switch, lookup, wait)
    for depth, client in enumerate((0x22479000, 0x22476000)):
        send = single(rows, "provider client send", name="iLOEvents", task=client, depth=depth)
        reply = single(rows, "provider client reply", request=send["request"], client=client, task=send["worker"])
        ordered(rows, send, reply)


def check_turns(rows: Rows, prior: Rows) -> None:
    starts = [i for i, row in enumerate(rows) if row["event"] == RESUME]
    assert starts[0] == 0 and len(starts) == 119
    assert rows[0]["task"] == prior[-2]["next_task"] == NET and rows[0]["entry"] == prior[-2]["pc"]
    for start, end in zip(starts, starts[1:]):
        turn = rows[start:end]
        switches = matching(turn, SWITCH)
        following = rows[end]
        if switches:
            switch, = switches
            assert switch["task"] == turn[0]["task"]
            assert (switch["next_task"], switch["pc"]) == (following["task"], following["entry"])
        elif turn[-1]["event"] == CLOCK:
            assert turn[-1]["task"] == turn[0]["task"]
        else:
            assert turn[-1]["event"] == "xeplat native platform reply copied"
            assert turn[0]["task"] == turn[-1]["worker"] == following["task"]
            assert turn[-2]["operation"] == 106 and turn[-2]["resume"] == following["entry"]


def check(rows: Rows, prior: Rows, arm: dict, earlier: Rows) -> None:
    check_turns(rows, prior)
    check_services(rows)
    check_network(rows)
    assert len(matching(rows, CLOCK)) == 44
    _, remaining = rearmed_wait(arm, earlier, prior + rows)
    assert remaining == 360755778
    assert rows[-2]["event"] == SWITCH and rows[-2]["next_task"] == 0x24118000
    assert rows[-1]["event"] == "native peer timer wait" and rows[-1]["handle"] == 55


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    prior = load_rows(PRIOR)
    arm, earlier = pending_wait()
    controls = [(SWITCH, "pc"), (SWITCH, "next_task"), (LOG, "receive"), (RETURN, "count"), (ENDPOINT, "offered"), (DIRECTORY, "tag"),
                (DIRECTORY, "released"), (VIEW, "physical"), (OFFER, "mutex"), (PAGE, "request"),
                (BUFFER, "local"), (BLOCKED, "receiver"), (BLOCKED, "cursor")]
    verify(EXPECTED, "DVI_SERVICES", lambda rows: check(rows, prior, arm, earlier), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
