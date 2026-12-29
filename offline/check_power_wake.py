"""Follow the power timer wake, native site sequence and two synthetic GPIO cases."""

import sys

from check_fan_deadline import power_wake
from check_peci_clients_trace import verify
from check_snmp_log import EXPECTED as PRIOR
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

POWER, GPIO = 0x23990000, 0x23240000
SITE = "power startup site"
READ = "synthetic power board read"
WRITE = "simulated power board store"
REQUEST = "power board request"
SOURCE = "listener peer source during PJFS dispatch"
SPLIT = "PJFS split destination verified"
COPY = "native single-page service copy"
HOST = "hostService payload copied"
ACTIVATE = "cold startup peer scheduled"
SWITCH = "native task switch"
RESUME = "partition resumed with verified initial mapping"
EXPECTED = PRIOR.with_name("power-wake.ndjson.gz")
HIGH = PRIOR.with_name("power-wake-high.ndjson.gz")


def check_board(rows: Rows, sample: int) -> None:
    copies = [x for x in matching(rows, COPY) if POWER in (x["task"], x["worker"])]
    sequence = []
    for i, (peer, size, length) in enumerate([(0x240A6000, 268, 268)] + [(GPIO, 12, 515)] * 3):
        call, reply = copies[i*2:i*2+2]
        assert call["task"] == reply["worker"] == POWER and call["worker"] == reply["task"] == peer
        assert call["length"] == size and reply["length"] == length
        assert call["tx"] == reply["rx"] and call["rx"] == reply["tx"]
        sequence.append(call)
        if i:
            offset = (6, 16, 25)[i-1]
            command, mask = [(0xDE1, 8192), (0xDE1, 256), (0xCE1, 0)][i-1]
            req = single(rows, REQUEST, offset=offset)
            read = single(rows, READ, offset=offset)
            assert (req["command"], req["mask"], req["task"]) == (command, mask, POWER)
            assert (read["pc"], read["sample"], read["task"]) == (0x10B30 if mask else 0x10AFC, sample, GPIO)
            sequence.extend([req, read])
            if mask:
                store = single(rows, WRITE, offset=offset)
                assert (store["task"], store["pc"], store["sample"]) == (GPIO, 0x10B44, sample | (mask >> 8))
                sequence.append(store)
        sequence.append(reply)
    assert len(copies) == 8 and len(matching(rows, WRITE)) == 2
    ordered(rows, *sequence)


def check(rows: Rows, sample: int) -> None:
    prior = load_rows(PRIOR)
    assert len(rows) == 1986 and len(matching(rows, RESUME)) == 252
    assert rows[0]["task"] == prior[-2]["next_task"] == 0x25753000 and rows[0]["entry"] == prior[-2]["pc"]
    timer = load_rows(PRIOR.with_name("beacon-retry.ndjson.gz"))[-1]
    earlier = load_rows(PRIOR.with_name("power-delay.ndjson.gz"))
    wait = single(earlier, "native peer timer wait", task=POWER, handle=47)
    power_wake(rows, timer, matching(prior, "modeled runnable clock sample")[-1]["now"], wait["deadline"])
    sends = matching(rows, SOURCE)
    assert [(r["command"], r["descriptor"]) for r in sends] == [
        (8, 0xA8F4), (13, 0xA8D0), (13, 0xA8D0), (4, 0xA930), (9, 0xA90C)]
    split = single(rows, SPLIT)
    assert split["physical"] == 0x22D17000 and split["request"] == sends[2]["request"]
    ordered(rows, sends[2], split, sends[3])
    sites = matching(rows, SITE)
    assert [r["pc"] for r in sites] == [
        0x1D590, 0x3EB04, 0x3EB08, 0x3EB40, 0x5C14C, 0x3EB48, 0x5C14C, 0x3EB58, 0x5F9B4, 0x5F9B8,
        0x3EB8C, 0x22704, 0x5C14C, 0x5C14C, 0x5C14C, 0x5C14C, 0x10630, 0x5C14C, 0x5C14C]
    assert [r["result"] for r in sites if "result" in r] == [0, 1, 0, 1, 0, 0, 13] + [1]*6
    assert (sites[8]["command"], sites[8]["length"]) == (11, 268)
    check_board(rows, sample)
    first, last = matching(rows, "host transfer stores")
    ordered(rows, sites[8], first, last, sites[9])
    a, b, c, d = matching(rows, HOST)
    for tx, rx in ((a, b), (c, d)):
        assert tx["sender"] == rx["receiver"] == POWER and tx["receiver"] == rx["sender"] == 0x23607000
        assert tx["tx"] == rx["rx"] and tx["rx"] == rx["tx"]
        assert tx["length"] == tx["stores"] * 4 == 4360 and rx["length"] == rx["stores"] * 4 == 4364
    logs = matching(rows, "power manager BLACKBOX delivery")
    assert len(logs) == 7 and all(r["length"] == 4164 and r["handle"] == 100 for r in logs)
    ordered(rows, sites[11], a, b, *logs, sites[16], c, d)
    children = matching(rows, ACTIVATE)
    assert [(x["task"], x["handle"], x["entry"], x["name"]) for x in children] == [
        (0x2397E000, 138, 0x20E50, "pwrmgr_host_transition_task"),
        (0x23978000, 154, 0x22BC4, "pwrmgr_host_power_shutdown_task")]
    for child in children:
        switch = single(rows, SWITCH, task=POWER, operation=54, handle=child["handle"])
        assert switch["next_task"] == child["task"] and switch["pc"] == child["entry"]
    ran = single(rows, RESUME, task=0x2397E000)
    blocked = single(rows, "native semaphore wait on unowned object", task=0x2397E000)
    assert blocked["handle"] == 122 and blocked["selected"] == POWER
    ordered(rows, children[0], ran, blocked, children[1], rows[-1])
    assert rows[-1]["next_task"] == 0x23978000 and rows[-1]["operation"] == 54


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 3)
    assert len(sys.argv) == 1 or sys.argv[2] in ("0", "255")
    controls = [(RESUME, "entry"), (SOURCE, "descriptor"), (SPLIT, "physical"), (SITE, "pc"),
                (REQUEST, "mask"), (READ, "sample"), (WRITE, "pc"), (HOST, "stores"), (ACTIVATE, "entry"),
                ("power delay argument", "duration"), ("idle clock delivery", "counter")]
    for value, path in ((0, EXPECTED), (255, HIGH)):
        log = sys.argv[1] if len(sys.argv) == 3 and int(sys.argv[2]) == value else None
        verify(path, "POWER_WAKE", lambda rows: check(rows, value), controls, log)
    pairs = zip(load_rows(EXPECTED), load_rows(HIGH), strict=True)
    differences = [(a, b) for a, b in pairs if a != b]
    assert len(differences) == 5
    assert all(a["event"] in (READ, WRITE) and dict(a, sample=b["sample"]) == b for a, b in differences)
