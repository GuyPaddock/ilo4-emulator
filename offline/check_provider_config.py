"""Bind the partition 26 service exchange to the original directory and PJFS pages."""

import sys

from check_eeprom_sync import EXPECTED as SYNC, REGISTER
from check_ilo_endpoint import ENDPOINT, EXPECTED as DIRECTORY
from check_peci_clients_trace import verify
from check_second_log import CLIENT as PARENT, COPY, EXPECTED as SECOND
from check_thermal_workers_trace import LOOKUP, Rows, load_rows, matching, ordered, single

EXPECTED = SECOND.with_name("provider-config.ndjson.gz")
CLIENT = 0x24115000
WORKER = 0x24088000
OPEN = "svcsILO filesystem request"
WRITE = "configuration payload submitted"
DONE = "PJFS client reply completed"
PAIR = "iLOService paired and queued receives"
STORES = "host transfer stores"
BOARD = "synthetic i2c register input"
CLOCK = "partition 26 boot clock sample"
XEPLAT = "xeplat native platform reply copied"
END = "partition 26 filesystem header and path delivered"


def check_file(rows: Rows, previous: Rows) -> None:
    path = "i:/vol0/cfg/ilo.bin"
    single(previous, OPEN, path=path, task=PARENT, command=8)
    single(previous, "partition 25 filesystem reply prepared", command=8, third=2, first=0xFFFFFFFF)
    requests = matching(rows, OPEN)
    for task, sequence in ((PARENT, [8, 13, 9, 8, 12, 9, 8, 12, 9]), (WORKER, [8, 12, 9])):
        calls = [r for r in requests if r["task"] == task]
        assert [r["command"] for r in calls] == sequence
        for request in calls:
            assert request["path"] == (path if request["command"] == 8 else "")
            assert request["reply_capacity"] == (18 if request["command"] == 12 else 0)
    write = single(rows, WRITE, task=PARENT)
    submission = single(rows, OPEN, task=PARENT, command=13, descriptor=write["descriptor"])
    completed = single(rows, "partition 25 filesystem reply prepared", command=13, first=18, third=0)
    reads = matching(rows, DONE, second_bytes=18)
    assert [r["task"] for r in reads] == [WORKER, PARENT, PARENT]
    assert all(r["digest"] == write["digest"] and r["status"] == 0 for r in reads)
    ordered(rows, write, submission, completed, *reads)


def check(rows: Rows, previous: Rows, semaphore: dict, endpoint: dict) -> None:
    check_file(rows, previous)
    acquired = single(rows, LOOKUP, task=CLIENT, name="SVCSILO_CLNT_SEM", handle=139,
                      response_word=0, target=semaphore["broker_record"])
    lookup = single(rows, LOOKUP, task=CLIENT, name="iLOService", handle=142,
                    response_word=0, target=endpoint["endpoint"])
    server = endpoint["task"]
    sent = single(rows, COPY, task=CLIENT, worker=server, length=268, advance=32, reply=0)
    pair = single(rows, PAIR, task=server, paired=sent["rx"], client=sent["tx"],
                  endpoint=endpoint["peer"], selected=PARENT)
    assert pair["paired"] != pair["queued"]
    reply = single(rows, COPY, task=server, worker=CLIENT, length=268, advance=16, reply=1,
                   tx=sent["rx"], rx=sent["tx"])
    for copy in (sent, reply):
        stores = single(rows, STORES, sender=copy["task"], receiver=copy["worker"], tx=copy["tx"],
                        rx=copy["rx"], words=67, count=268)
        ordered(rows, copy, stores)
    board = single(rows, BOARD, task=CLIENT, physical=0xC000000C, pc=0x28438, size=2, sample=4)
    clocks = matching(rows, CLOCK)
    assert [r["pc"] for r in clocks] == [0x28494, 0x28498, 0x284A8, 0x284AC]
    assert [r["physical"] for r in clocks] == [0xC0000098, 0xC000009C] * 2
    assert all(r["task"] == CLIENT and r["size"] == 4 for r in clocks)
    assert [r["value"] for r in clocks[:2]] == [r["value"] for r in clocks[2:]]
    platform = single(rows, LOOKUP, task=CLIENT, name="xeplat_service", handle=144, response_word=0)
    request = single(rows, "xeplat received request", task=CLIENT, queue_depth=0)
    result = single(rows, XEPLAT, task=CLIENT, request=request["request"], receiver=request["receiver"])
    assert len(bytes.fromhex(result["reply_hex"])) == 40
    directory = single(rows, "partition 26 filesystem request", task=CLIENT, command=18, path="i:/vol0/cfg")
    last = single(rows, END, client=CLIENT, descriptor=directory["descriptor"], header_bytes=72, path_bytes=12)
    ordered(rows, acquired, lookup, sent, pair, reply, board, *clocks, platform, request, result, directory, last)
    assert last is rows[-1]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    previous = load_rows(SECOND)
    semaphore = single(load_rows(SYNC), REGISTER, directory_slot=208)
    endpoint = single(load_rows(DIRECTORY), ENDPOINT, slot=210)
    controls = [(OPEN, "command"), (WRITE, "descriptor"), (LOOKUP, "target"), (COPY, "rx"),
                (PAIR, "paired"), (STORES, "words"), (BOARD, "sample"), (CLOCK, "value"),
                (XEPLAT, "request"), (END, "path_bytes")]
    verify(EXPECTED, "PROVIDER_CONFIG", lambda rows: check(rows, previous, semaphore, endpoint),
           controls, sys.argv[1] if len(sys.argv) == 2 else None)
