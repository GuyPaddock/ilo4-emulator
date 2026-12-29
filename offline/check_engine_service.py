"""Follow the engine through two local exchanges and the intervening filesystem calls."""

import sys

from check_peci_clients_trace import verify
from check_thermal_workers_trace import COPY, RESUME, SWITCH, Rows, load_rows, matching, single
from check_usb_repoll import COMPLETE, ENGINE, LOOKUP, PJFS, EXPECTED as PRIOR

EXPECTED = PRIOR.with_name("engine-service.ndjson.gz")
WEB, PROVIDER, WORKER = 0x25759000, 0x240A6000, 0x24088000
TRANSFER = "engine service copy"
SOURCE = "engine source during PJFS dispatch"
PAIR = "iLOService paired and queued receives"
STORES = "host transfer stores"
END = "engine directory return"


def filesystem(rows: Rows, client: int, size: int) -> None:
    """Pair each filesystem operation with its own descriptor and reply."""
    label = "dvi" if client == ENGINE else "partition 40"
    part = 1 if client == ENGINE else 40
    send = f"{label} filesystem request"
    header = f"{label} filesystem header and path delivered"
    prepare = f"partition {part} filesystem reply prepared"
    calls = [r for r in rows if r["event"] in (send, header, prepare, COMPLETE)]
    assert [r["event"] for r in calls] == [send, header, prepare, COMPLETE] * 3
    for i, (cmd, length) in enumerate(((8, 0), (12, size), (9, 0))):
        request, delivery, prepared, reply = calls[4*i:4*i+4]
        assert request["task"] == delivery["client"] == reply["task"] == client
        assert delivery["worker"] == prepared["task"] == reply["worker"] == PJFS
        assert delivery["descriptor"] == request["descriptor"]
        assert delivery["receive_request"] == 0x22D488C0
        assert (delivery["header_bytes"], delivery["path_bytes"]) == (72, 24 if i == 0 else 0)
        assert request["command"] == prepared["command"] == cmd
        assert request["reply_capacity"] == reply["second_bytes"] == length
        assert reply["first_bytes"] == 16 and reply["status"] == 0
        if client == ENGINE:
            single(rows, SOURCE, task=ENGINE, worker=PJFS, command=cmd, descriptor=request["descriptor"],
                   receiver=delivery["receive_request"], request=0x2249DAC0)


def check(rows: Rows) -> None:
    """Verify task continuity, paired endpoints, page splits and service completion."""
    prior = load_rows(PRIOR)
    assert len(rows) == 122 and rows[0]["entry"] == prior[-1]["resume"]
    assert rows[0]["task"] == prior[-1]["task"] == ENGINE
    forbidden = {"words", "path", "digest", "sha256", "payload", "message", "first", "second",
                 "third", "fourth", "payload_hex", "reply_hex"}
    assert not any(forbidden.intersection(row) for row in rows)
    switches = matching(rows, SWITCH)
    # PJFS stays current after completing a reply. Its next observation is not a dispatch.
    resumes = []
    for index, row in enumerate(rows):
        if row["event"] != RESUME:
            continue
        if index and rows[index - 1]["event"] == COMPLETE:
            assert row["task"] == rows[index - 1]["worker"] == PJFS
        else:
            resumes.append(row)
    assert len(matching(rows, RESUME)) == 25
    assert len(switches) == 18 and len(resumes) == 19
    for start, switch, end in zip(resumes, switches, resumes[1:]):
        assert start["task"] == switch["task"] and switch["state"] == 21
        assert (switch["next_task"], switch["pc"]) == (end["task"], end["entry"])
    assert [r["task"] for r in resumes] == [
        ENGINE, WEB, *([PJFS, WEB] * 3), ENGINE, *([PJFS, ENGINE] * 3), PROVIDER, WORKER, PROVIDER, ENGINE]
    request, reply, call = matching(rows, TRANSFER)
    first = prior[-3]
    assert first["name"] == "webconfig" and first["handle"] == 210
    second = single(rows, LOOKUP, task=ENGINE, name="iLOService", handle=211, response_word=0)
    for transfer, lookup, length, split, pages in (
        (request, first, 3080, [3080], 4), (reply, first, 3340, [2796, 544], 5),
        (call, second, 268, [268], 2),
    ):
        assert transfer["endpoint"] == lookup["target"] and transfer["reference"] == lookup["reference"]
        assert transfer["length"] == 4 * transfer["stores"] == length
        assert (transfer["split"], transfer["pages"]) == (split, pages)
    assert request["sender"] == reply["receiver"] == call["sender"] == ENGINE
    assert request["receiver"] == reply["sender"] == WEB
    assert request["tx"] == reply["rx"] == call["tx"] == 0x2249DAC0
    assert request["rx"] == reply["tx"] == 0x2575F0C0
    assert request["peer"] == reply["peer"] == 0x2575F100
    assert rows.index(request) < rows.index(reply) < rows.index(second) < rows.index(call)
    filesystem(rows[rows.index(request):rows.index(reply)], WEB, 10)
    filesystem(rows[rows.index(reply):rows.index(second)], ENGINE, 68)
    assert call["receiver"] == PROVIDER
    pair = single(rows, PAIR, task=PROVIDER, paired=call["rx"], client=call["tx"],
                  endpoint=call["peer"], selected=WORKER)
    assert pair["queued"] != pair["paired"]
    wait = single(rows, "second iLOService worker waiting", task=WORKER, handle=233, selected=PROVIDER)
    copied = single(rows, COPY, task=PROVIDER, worker=ENGINE, tx=call["rx"], rx=call["tx"],
                    reply=1, advance=16, declared=268, length=268)
    stores = single(rows, STORES, sender=PROVIDER, receiver=ENGINE, tx=call["rx"], rx=call["tx"], count=268)
    assert rows.index(call) < rows.index(pair) < rows.index(wait) < rows.index(copied) < rows.index(stores)
    assert rows[-3] == single(rows, LOOKUP, task=ENGINE, name="secmgr_service", response_word=0, handle=213)
    assert rows[-1] == single(rows, END, task=ENGINE, handle=213, resume=rows[-2]["resume"])


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    controls = [(RESUME, "entry"), (SWITCH, "pc"), (TRANSFER, "stores"), (TRANSFER, "reference"),
                (TRANSFER, "rx"), (SOURCE, "descriptor"), (COMPLETE, "first_bytes"), (PAIR, "paired"),
                (COPY, "rx"), (STORES, "count"), (END, "handle")]
    verify(EXPECTED, "ENGINE_SERVICE", check, controls, sys.argv[1] if len(sys.argv) == 2 else None)
