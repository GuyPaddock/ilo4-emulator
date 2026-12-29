"""Follow the post-retry platform calls and a local client through two NetworkService replies."""

import sys

from check_beacon_retry import EXPECTED as PRIOR, PEER, exchange
from check_beacon_start import COPY as WEB, LOOKUP, RESUME, SWITCH
from check_busy_worker import COPY as SERVICE
from check_busy_worker import CALL, CLOCK
from check_fan_deadline import network_client_time
from check_peci_clients_trace import verify
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = PRIOR.with_name("network-client.ndjson.gz")
CLIENT, SERVER = 0x25E86000, 0x2250F000
PLATFORM = "svcsILO platform reference"
REPLY = "xeplat native platform reply copied"
SPLIT = "PJFS split destination verified"
PAGE = "partition 44 network lookup reply page"
REQUEST = "NetworkService request delivered"
RESPONSE = "NetworkService reply delivered"
BUFFER = "partition 44 buffer copied"
BLOCKED = "partition 44 InetServer send blocked"


def platform_calls(rows: Rows) -> None:
    client, worker = 0x240A9000, 0x23617000
    calls = matching(rows, PLATFORM)
    assert [r["local"] for r in calls] == [0xCA848, 0xCA854, 0xCA854]
    read = single(rows, "shared boot FYI page mapped", task=client)
    assert (read["physical"], read["local"], read["first_read"]) == (0x67FF0000, 0x89000, 4)
    groups = zip(calls, matching(rows, "idle xeplat receive checked"), matching(rows, "xeplat received request"),
                 matching(rows, REPLY), matching(rows, "xeplat rearmed receive without pending request"),
                 matching(rows, "xeplat listener waiting after draining requests"), strict=True)
    ordered(rows, calls[0], read, calls[1], calls[2])
    positions = {id(r): i for i, r in enumerate(rows)}
    sequence = []
    for group in groups:
        ref, idle, request, reply, armed, wait = group
        sequence.extend(group)
        switch = rows[positions[id(ref)] + 2]
        assert switch["event"] == SWITCH
        assert (switch["task"], switch["handle"], switch["operation"], switch["state"]) == (client, 412, 152, 21)
        assert ref["task"] == request["task"] == reply["task"] == wait["selected"] == client
        assert ref["handle"] == 412 and ref["reference"] == 0x24073980 and ref["endpoint"] == 0x2637CA40
        assert ref["fyi_page"] == read["physical"] | 0xFF2
        assert idle["worker"] == reply["worker"] == armed["task"] == wait["task"] == worker
        assert request["request"] == reply["request"] and request["queue_depth"] == 0
        assert idle["receive"] == request["receiver"] == reply["receiver"] == armed["receiver"] == wait["receiver"]
        assert idle["descriptor"] == armed["descriptor"]
    ordered(rows, *sequence)


def peer_transfers(rows: Rows, prior: Rows) -> None:
    opened, *writes, flush, close = matching(rows, "partition 44 filesystem request")
    assert opened["task"] == PEER and (opened["descriptor"], opened["command"]) == (0x6ADDC, 8)
    assert [flush["command"], close["command"]] == [4, 9]
    assert len(writes) == 4
    sequence = [opened]
    for request, payload, split in zip(writes, matching(rows, "PJFS request payload captured"),
                                       matching(rows, SPLIT), strict=True):
        sequence.extend((payload, request, split))
        assert request["descriptor"] == payload["descriptor"] == 0x6ADB8
        assert request["task"] == payload["task"] == split["task"] == PEER
        assert request["command"] == 13 and payload["size"] == 2048
        assert (split["worker"], split["page"], split["physical"]) == (0x22D3F000, 0x16046000, 0x22D17000)
    ordered(rows, *sequence, flush, close)
    first, second = matching(rows, WEB)
    exchange(first, second, single(prior, LOOKUP, task=PEER, name="webconfig"), PEER, 0x25759000, (3080, 3340))
    send, reply = matching(rows, SERVICE)
    blocked = single(rows, "partition 19 client blocked")
    assert blocked["selected"] == 0x23844000 and blocked["depth"] == 0
    assert blocked["request"] == send["tx"] and blocked["server"] == send["peer"]
    ordered(rows, send, blocked, reply)
    assert send["reference"] == reply["reference"] and send["endpoint"] == reply["endpoint"]
    assert send["sender"] == reply["receiver"] == blocked["task"] == PEER
    assert send["receiver"] == reply["sender"] == blocked["selected"]
    assert send["tx"] == reply["rx"] and send["rx"] == reply["tx"]
    assert (send["length"], reply["length"]) == (16456, 1880)


def network_calls(rows: Rows) -> None:
    page = single(rows, PAGE, task=CLIENT)
    driver, service, absent = matching(rows, LOOKUP, task=CLIENT)
    assert [driver["name"], service["name"], absent["name"]] == ["IODNETCFG", "NetworkService", "BB_VCOM_MSG_Q"]
    assert (driver["response_word"], service["response_word"], absent["response_word"]) == (0, 0, 138)
    assert (driver["first_page"], driver["second_page"]) == (0x25E88000, 0x25E87000)
    assert page["physical"] == driver["second_page"] and page["local"] + 16 == driver["cursor"] == 0x11B020
    assert driver["descriptor"] == 0x11AF18 and service["leaf"] == driver["leaf"]
    for row, handle, target in ((driver, 396, 0x221BF840), (service, 397, 0x2637E3C0)):
        assert row["handle"] == row["new_total"] == row["previous_total"] + 1 == handle
        assert row["target"] == target and row["reference"] == row["leaf"] + ((handle - 54) % 64) * 64
    # The same request records are reused. Check order and cursor movement separately.
    sequence = [page, driver, service, absent]
    for start, tx, rx in zip((0x11AFCC, 0x11AFD4), matching(rows, REQUEST), matching(rows, RESPONSE), strict=True):
        sequence.extend((tx, rx))
        sent = rows.index(tx)
        switch = rows[sent + 1]
        assert switch["task"] == CLIENT and switch["handle"] == service["handle"] and switch["state"] == 21
        assert tx["sender"] == rx["receiver"] == CLIENT and tx["receiver"] == rx["sender"] == SERVER
        assert tx["tx"] == rx["rx"] == 0x25E89140 and tx["rx"] == rx["tx"] == 0x2251DD40
        assert tx["source"] == start and rx["destination"] == start + 32
        assert tx["destination"] == rx["source"] + 32 == 0x40E1C
        assert tx["length"] == rx["length"] == 860 and tx["pages"] == rx["pages"] == 4
    copied = single(rows, BUFFER)
    blocked = single(rows, BLOCKED)
    ordered(rows, *sequence, copied, blocked)
    assert copied["request"] == blocked["request"] == 0x25E89140
    assert copied["receiver"] == blocked["receiver"] == 0x26380600
    assert (copied["address"], copied["physical"], copied["destination"]) == (0x1807ADBC, 0x25DF0DBC, 0x2059D730)
    assert copied["stores"] == [[0x200B301C, i, 4] for i in range(0, 24, 4)] + [[0x200B3038, 24, 4]]
    assert blocked["task"] == CLIENT and blocked["handle"] == 392 and blocked["cursor"] == 0x11BC88
    switch = rows[rows.index(blocked) + 1]
    assert (switch["task"], switch["handle"], switch["state"], switch["next_task"]) == (CLIENT, 392, 21, 0x25753000)


def check(rows: Rows) -> None:
    prior = load_rows(PRIOR)
    assert len(rows) == 2511 and rows[0]["event"] == RESUME
    assert rows[0]["task"] == prior[-2]["next_task"] == PEER and rows[0]["entry"] == prior[-2]["pc"]
    network_client_time(rows, prior[-1])
    calls = matching(rows, CALL)
    assert calls[0]["index"] == 4 and calls[0]["task"] == PEER
    assert [i for i, r in enumerate(calls) if "extra_budget" in r] == [55]
    assert calls[55]["extra_budget"] == 40000000 and calls[55]["continuation"] == 0x19D9D98
    assert [r["next_task"] for r in matching(rows, SWITCH, task=PEER, operation=90)] == [0x23617000, 0x2518D000]
    platform_calls(rows)
    peer_transfers(rows, prior)
    network_calls(rows)


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESUME, "entry"), (CLOCK, "counter"), (CLOCK, "target"), (CALL, "index"),
                (PLATFORM, "reference"), (PLATFORM, "fyi_page"), (REPLY, "receiver"), (SPLIT, "physical"),
                (WEB, "tx"), (SERVICE, "rx"), (PAGE, "physical"), (REQUEST, "source"), (RESPONSE, "destination"),
                (BUFFER, "address"), (BLOCKED, "cursor")]
    verify(EXPECTED, "NETWORK_CLIENT", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
