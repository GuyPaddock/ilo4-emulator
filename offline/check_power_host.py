"""Join the scheduled power manager's first hostService request to the published peer."""

import sys

from check_board_wait import CALL, EXPECTED as BOARD
from check_host_service import COPY, DIRECTORY, EXPECTED as HOST_TRACE, LOOKUP
from check_ip_return import CLIENT, EXPECTED as IP_TRACE, OEM
from check_peci_clients_trace import verify
from check_provider_config import DONE, EXPECTED as CONFIG, OPEN, WRITE
from check_thermal_workers_trace import Rows, load_rows, matching, ordered, single

EXPECTED = BOARD.with_name("power-host.ndjson.gz")
HANDOFF = BOARD.with_name("oem-handoff.ndjson.gz")
POWER = 0x23990000
WORKER = 0x240B1000
OEM_CLIENT = 0x249F6000
OEM_CHILD = 0x24070000
HOST_CLIENT = 0x23611000
SEND = "provider client send"
SHORT = "single descriptor event transfer"
SAMPLE = "exploratory svcsILO board read"
PAGE = "host shared synthetic ASM page"
PREPARED = "partition 25 filesystem reply prepared"
STORES = "OEM transfer stores"
HAND = "OEM worker selected with pending client"
PAYLOAD = "hostService payload copied"
REPLY = "provider client reply"


def check_handoff(rows: Rows, oem: dict, local: dict) -> None:
    assert len(rows) == 1
    single(rows, SHORT, task=WORKER, client=OEM, request=oem["request"], receive=local["receive"], count=40)
    assert oem["request"] != local["request"]


def check_file(rows: Rows, write: dict) -> None:
    calls = matching(rows, OPEN, task=CLIENT)
    replies = matching(rows, DONE, task=CLIENT)
    headers = matching(rows, PREPARED)
    assert len(calls) == 11 and len(replies) == len(headers) == 12
    sequence = []
    for i, (response, done) in enumerate(zip(headers, replies)):
        command = (8, 12, 9)[i % 3]
        count = 18 if command == 12 else 0
        if i:
            call = calls[i - 1]
            assert call["command"] == command and call["reply_capacity"] == count
            assert call["path"] == ("i:/vol0/cfg/ilo.bin" if command == 8 else "")
            sequence.append(call)
        assert response["command"] == command and response["third"] == 0
        assert response["first"] == (1 if command == 8 else count)
        assert done["worker"] == response["task"] and done["status"] == 0
        assert done["first_bytes"] == 16 and done["second_bytes"] == count
        if count:
            assert done["digest"] == write["digest"]
        sequence.extend([response, done])
    page = single(rows, PAGE, task=CLIENT, physical=0xD0000000, local=4096, offset=0x360, width=1, pc=0x1AA18)
    ordered(rows, replies[5], page, calls[5])
    sleep = single(rows, "timer blocked into idle", task=CLIENT, handle=393, remaining_q32=10 << 32)
    ordered(rows, *sequence, sleep)


def check_oem(rows: Rows) -> None:
    send = single(rows, SEND, task=HOST_CLIENT, handle=108, worker=WORKER, depth=1, name="iLOEvents")
    reply = single(rows, REPLY, task=WORKER, client=HOST_CLIENT, request=send["request"], value=22)
    first, second = matching(rows, LOOKUP, name="OEM_service")
    assert first["task"] == OEM_CLIENT and first["handle"] == 107
    assert first["response_word"] == second["response_word"] == 0 and first["target"] == second["target"]
    call = single(rows, COPY, task=OEM_CLIENT, worker=OEM, length=144, reply=0)
    response = single(rows, COPY, task=OEM, worker=OEM_CLIENT, length=272, reply=1, tx=call["rx"], rx=call["tx"])
    stores = matching(rows, STORES)
    assert len(stores) == 2
    for copy, store in zip((call, response), stores):
        assert (copy["tx"], copy["rx"]) == (store["tx"], store["rx"])
        assert store["words"] * 4 == store["count"] == copy["length"]
    pending = single(rows, HAND, task=OEM, selected=OEM_CHILD, tx=call["tx"], rx=call["rx"], client=OEM_CLIENT)
    clocks = matching(rows, SAMPLE, task=OEM_CHILD)
    assert [r["pc"] for r in clocks] == [0x456A8, 0x456AC, 0x456BC, 0x456C0] * 2
    assert [r["physical"] for r in clocks] == [0xC0000098, 0xC000009C] * 4
    idle = matching(rows[:rows.index(call)], "idle clock delivery")[-1]
    assert [r["value"] for r in clocks] == [idle["counter"], 0] * 4
    ordered(rows, send, reply, first, call, stores[0], pending, *clocks, response, stores[1], second)


def check(rows: Rows, write: dict, earlier: dict, directory: dict) -> None:
    check_file(rows, write)
    check_oem(rows)
    clients = matching(rows, LOOKUP, name="hostService")
    assert [r["partition"] for r in clients] == [20, 5, 32, 16, 30, 21]
    assert all(r["response_word"] == 0 and r["target"] == directory["endpoint"] for r in clients)
    power = clients[0]
    assert power["task"] == POWER and power["handle"] == 93 and power["descriptor"] == earlier["descriptor"]
    copy = single(rows, PAYLOAD, sender=POWER, receiver=directory["task"], reference=power["reference"],
                  endpoint=power["target"], peer=directory["peer"], length=4360, capacity=4364,
                  command=9, pages=5, stores=1090, split=[828, 3532])
    switch = single(rows, "native task switch", task=POWER, handle=93, operation=152,
                    state=21, next_task=clients[1]["task"])
    ordered(rows, *clients, copy, switch)
    assert switch is rows[-1]


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    log = sys.argv[1] if len(sys.argv) == 2 else None
    board = load_rows(BOARD)
    single(board, CALL, name="OEM_service", child=OEM)
    oem = single(board, SEND, task=OEM, name="iLOEvents", worker=WORKER)
    prior = load_rows(IP_TRACE)
    local = single(prior, "local event reply", client=CLIENT, task=WORKER)
    single(prior, OPEN, task=CLIENT, command=8, path="i:/vol0/cfg/ilo.bin")
    verify(HANDOFF, "OEM_HANDOFF", lambda rows: check_handoff(rows, oem, local),
           [(SHORT, k) for k in ("request", "receive", "count")], log)
    write = single(load_rows(CONFIG), WRITE)
    earlier = single(load_rows(BOARD.with_name("fan-retry.ndjson.gz")), LOOKUP, task=POWER,
                     name="hostService", response_word=138)
    directory = single(load_rows(HOST_TRACE), DIRECTORY, slot=211)
    controls = [(PREPARED, "first"), (OPEN, "reply_capacity"), (DONE, "second_bytes"), (PAGE, "offset"),
                (SEND, "depth"), (REPLY, "request"), (HAND, "selected"), (STORES, "words"), (SAMPLE, "pc"),
                (LOOKUP, "target"), (PAYLOAD, "reference"), (PAYLOAD, "endpoint"), (PAYLOAD, "stores"),
                (PAYLOAD, "command"), (PAYLOAD, "capacity"), (PAYLOAD, "pages")]
    verify(EXPECTED, "POWER_HOST", lambda rows: check(rows, write, earlier, directory), controls, log)
