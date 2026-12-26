"""Check which client owns the I2C transaction across consecutive fan waits."""

import sys

from check_fan_retry_trace import COPY, DELAY, EXPECTED as RETRY, LOOKUP, TIMEOUT, WAIT
from check_peci_clients_trace import verify
from check_peci_start_trace import Rows, load_rows, matching, single
from check_thermal_workers_trace import ordered

EXPECTED = RETRY.with_name("eeprom-queue.ndjson.gz")
QUEUE = "I2C queue at fan retry"
POLL = "EEPROM poll instruction"
ACK = "ACK queued transfer"
RTC = "RTC queued transfer"
RETURN = "EEPROM cache client instruction"
RETRYING = "EEPROM poll requeued"
BOUNDARY = "svcsILO poll boundary"
BLOCK = "timer blocked into idle"
MAP = "network client source mapped"
SEND = "NetworkService request delivered"
REPLY = "NetworkService reply delivered"
ROM = "ROM worker view mapped"


def check_peers(rows: Rows, fan: int) -> None:
    """Verify both sides of each late network transfer and continued fan retries."""
    for task, name in [(fan, "pwrmgr_api"), (581074944, "pwrmgr_api"),
                       (597229568, "hostService"), (593616896, "iLOService")]:
        assert [r["response_word"] for r in matching(rows, LOOKUP, task=task, name=name)] == [138] * 16
    waits = [r for r in rows if r["event"] in (WAIT, BLOCK) and r["task"] == fan]
    assert len(waits) == 16 and all(r["handle"] == 407 and r["remaining_q32"] == DELAY for r in waits)
    assert not matching(rows, "HEALTH fan output or release site")
    single(rows, ROM, task=0x23BCD000, physical=0x22CA5000, first=1)
    samples = matching(rows, "HEALTH CPU selector read")
    assert len(samples) == 3 and len({r["task"] for r in samples}) == 2
    assert all((r["pc"], r["physical"], r["value"]) == (0x834B4, 0x80200070, 0) for r in samples)
    transfers = []
    for view, send, reply, source in zip(matching(rows, MAP), matching(rows, SEND),
                                         matching(rows, REPLY), (42484, 42472), strict=True):
        assert view["task"] == send["sender"] == reply["receiver"] == 0x2411B000
        assert view["handle"] == 137 and view["physical"] == 605147136
        assert view["endpoint"] == 641196992 and view["address"] & 4095 == source & 4095
        assert send["source"] == source and send["receiver"] == reply["sender"] == 575729664
        assert (send["tx"], send["rx"]) == (reply["rx"], reply["tx"])
        assert send["first"] == 316 and reply["first"] == send["length"] == reply["length"] == 860
        transfers.extend((view, send, reply))
    ordered(rows, *transfers)


def check(rows: Rows, prior: Rows, retry: dict) -> None:
    queue = single(rows, QUEUE)
    assert queue is rows[0] and queue["now"] == retry["now"]
    rtc = single(prior, RTC)
    pending = single(prior, "I2C client queued during PECI wait")
    previous = matching(prior, POLL)[-1]
    client, worker = pending["task"], rtc["receiver"]
    assert queue["client"] == previous["task"] == client and queue["worker"] == worker
    assert previous["pc"] == 0x175EC and previous["count"] == 8
    assert queue["rtc"] == rtc["sender"] and queue["request"] == pending["request"]
    assert queue["tx"] == rtc["tx"] and queue["rx"] == rtc["rx"]
    timer = matching(prior, BLOCK, task=worker)[-1]
    assert timer["handle"] == 47 and queue["deadline"] == timer["deadline"]
    clock = next(r for r in matching(rows, "idle clock delivery") if r["now"] >= timer["deadline"])
    assert clock["now"] - timer["deadline"] == 4295
    first = single(rows, COPY, task=worker, worker=rtc["sender"], tx=rtc["rx"], rx=rtc["tx"],
                   length=1032, status_word=29, request_offset=9)
    ack = single(rows, ACK, sender=client, receiver=worker, tx=pending["request"], rx=rtc["rx"], size=1116)
    returned = single(rows, "RTC returns to I2C queue", task=rtc["sender"], request=rtc["tx"],
                      server=queue["server"], depth=1)
    second = single(rows, COPY, task=worker, worker=client, tx=ack["rx"], rx=ack["tx"],
                    length=1032, status_word=29, request_offset=0)
    again = single(rows, RTC, sender=rtc["sender"], receiver=worker, tx=rtc["tx"], rx=rtc["rx"], size=1116)
    result = single(rows, RETURN, task=client, pc=0x24D1C, r0=0, status_word=29, reply=second["reply_address"])
    failed = single(rows, POLL, task=client, pc=0x175F0, r0=29, count=8)
    sleep = single(rows, BLOCK, task=client, handle=189, remaining_q32=21474836)
    wake = single(rows, POLL, task=client, pc=0x175EC, count=7, caller=207)
    queued = single(rows, RETRYING, task=client, request=ack["tx"])
    before, after = matching(rows, BOUNDARY)
    for edge in (before, after):
        assert edge["owner"] == edge["fan"] == retry["owner"]
        assert edge["task"] == client and edge["state"] == 21 and edge["semaphore"] == retry["slot"]
    assert before["now"] < sleep["deadline"] <= after["now"] < sleep["deadline"] + (1 << 32) // 1000
    assert rows[-1] is after
    ordered(rows, queue, clock, first, ack, returned, second, again, result, failed, sleep, before, wake, queued, after)
    check_peers(rows, retry["owner"])


if __name__ == "__main__":
    assert len(sys.argv) in (1, 2)
    previous_rows, last = load_rows(TIMEOUT), load_rows(RETRY)[-1]
    controls = [(QUEUE, "deadline"), (QUEUE, "request"), (COPY, "status_word"), (ACK, "tx"),
                (RTC, "rx"), (RETURN, "r0"), (RETURN, "status_word"), (POLL, "count"),
                (BOUNDARY, "owner"), (BOUNDARY, "semaphore"), (RETRYING, "request"),
                (ROM, "physical"), (MAP, "endpoint"), (SEND, "first"), (REPLY, "length")]
    verify(EXPECTED, "EEPROM_QUEUE", lambda rows: check(rows, previous_rows, last), controls,
           sys.argv[1] if len(sys.argv) == 2 else None)
