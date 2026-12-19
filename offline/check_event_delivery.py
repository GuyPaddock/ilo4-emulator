"""Follow the first local feeder exchange and HEALTH's outstanding timer across dispatches."""

import gzip
import json
from pathlib import Path
import sys

from check_event_publication import EXPECTED as PUBLICATION, PREVIOUS, RESUME, read_continuation
from check_provider_receive_trace import matching

EXPECTED = PUBLICATION.with_name("health-event-delivery.ndjson.gz")


def load_rows(path: Path) -> list[dict]:
    with gzip.open(path, "rt") as stream:
        return [json.loads(line) for line in stream]


def after_publication(path: Path, publication: list[dict]) -> list[dict]:
    """Require the full older schedule, including both reload controls and the first send."""
    rows = read_continuation(path, load_rows(PREVIOUS))
    assert rows[:len(publication)] == publication
    return rows[len(publication):]


def check_feeder(publication: list[dict], rows: list[dict]) -> None:
    """Do not attribute a later sender's reply on the same receive handle to this feeder."""
    send, wait = publication[-2:]
    worker, feeder = send["receiver"], send["task"]
    assert worker == wait["worker"] and wait["request"] == send["paired"]
    assert worker != feeder
    active = None
    reply = None
    posted = False
    resumed = False
    for row in rows:
        event = row["event"]
        if event == RESUME:
            active = row["task"]
            if active == feeder:
                assert reply and row["partition"] == 25 and row["entry"] == 0x1780A28
                resumed = True
        elif event == "initial task supervisor reply" and active == worker and row["handle"] == wait["handle"]:
            assert row["status"] == 0
            if row["operation"] == 66:
                assert reply is None
                reply = row
            elif row["operation"] == 59:
                assert reply and row["r3"] == 108
                posted = True
        elif event == "provider endpoint wait" and row["task"] == feeder:
            assert active == feeder and resumed and posted and row["handle"] == 111
            return
    raise AssertionError("The original feeder has yet to enter its endpoint wait")


def check_replies(publication: list[dict], rows: list[dict]) -> None:
    """Request slots are reused. Match each reply against the last send before that reply."""
    first = publication[-2]
    active = None
    latest = {first["task"]: first}
    replies = []
    for row in rows:
        if row["event"] == RESUME:
            active = row["task"]
        elif row["event"] == "native iLOEvents send" and row["handle"] == first["handle"]:
            assert row["server"] == first["server"] and row["endpoint"] == first["endpoint"]
            assert row["task"] == active and row["paired"] == 127
            latest[active] = row
        elif row["event"] == "local event reply":
            assert row["task"] == active == first["receiver"]
            assert row["receive"] == first["paired"]
            assert (row["pointer"], row["value"], row["resume"]) == (1, 22, 0x1780A28)
            assert row["client"] in latest
            assert row["request"] == latest.pop(row["client"])["sender"]
            replies.append(row["client"])
    assert not latest and len(set(replies)) == len(replies) == 4
    assert replies == [r["task"] for r in matching(rows, "provider endpoint wait")]
    assert replies[0] == first["task"]
    short = matching(rows, "single descriptor event transfer")
    assert len(short) == 3
    for row in short:
        assert (row["task"], row["receive"]) == (first["receiver"], first["paired"])
        assert row["count"] == 40 and row["saved_r0"] == 58 and row["client"] != publication[-1]["task"]


def check_clocks(wait: dict, rows: list[dict]) -> None:
    """Link the timer returned by operation 67 to the real arm, block and later samples."""
    tick, = matching(rows, "provider standard tick wait")
    index = rows.index(tick)
    allocation, arm, switch = rows[index - 3:index]
    assert (allocation["operation"], allocation["handle"], allocation["status"]) == (67, 3, 0)
    assert (arm["operation"], arm["status"], switch["operation"], switch["state"]) == (70, 0, 153, 21)
    assert tick["clock"] == 0x203B65B4 and tick["task"] == switch["task"]
    pair, = matching(rows, "I2C request at provider tick wait")
    assert allocation["r3"] == arm["handle"] == switch["handle"] == tick["handle"] == pair["tick_handle"]
    assert pair["health"] == wait["task"] and pair["state"] == pair["health_state"] == pair["server_state"] == 21
    assert pair["request"] == pair["reverse"] == pair["tx"] and pair["peer"] == pair["rx"]
    samples = matching(rows, "pending EEPROM clocks")
    assert samples[0]["tick_deadline"] - samples[0]["standard"] == 3600 << 32
    for sample in samples:
        assert sample["client"] == pair["task"] and sample["worker"] == pair["worker"]
        assert sample["ticker"] == tick["task"] and sample["tick_deadline"] == tick["deadline"]
        assert sample["health_deadline"] == wait["deadline"]
        assert sample["high_res"] < sample["i2c_deadline"] == samples[0]["i2c_deadline"]
    assert all(a["counter"] <= b["counter"] for a, b in zip(samples, samples[1:]))
    end = rows[-1]
    assert end["event"] == "HEALTH waiting at NVDIMM dispatch" and rows[-2] is samples[-1]
    assert all(end[key] == wait[key] for key in ("timer", "task", "deadline", "retries"))
    assert end["remaining_q32"] == end["deadline"] - samples[-1]["high_res"] > 0
    assert end["remaining_q32"] < wait["remaining_q32"]
    assert not matching(rows, RESUME, task=wait["task"])
    selected = matching(rows, "native task switch")[-1]
    assert selected["next_task"] == end["selected"] and selected["pc"] == end["entry"]


def check(publication: list[dict], rows: list[dict]) -> None:
    check_feeder(publication, rows)
    check_replies(publication, rows)
    check_clocks(publication[-1], rows)
    post, = matching(rows, "xeplat receive posted before switch")
    i = rows.index(post)
    switch, rearm, resume = rows[i-2], rows[i-1], rows[i+1]
    assert switch["operation"] == 59 and switch["state"] == 0
    assert switch["task"] == rearm["task"] == post["task"]
    assert rearm["receiver"] == post["receiver"] and switch["next_task"] == post["selected"] == resume["task"]
    split, = matching(rows, "PJFS split destination verified")
    delivery = rows[rows.index(split) + 1]
    assert delivery["event"] == "bmc filesystem header and path delivered"
    assert delivery["client"] == split["task"] and delivery["worker"] == split["worker"]
    assert delivery["receive_request"] == split["receive"] and (split["first"], split["second"]) == (1312, 16)
    usb, = matching(rows, "USB interrupt task queued on driver")
    final = rows[-3]
    assert final["event"] == "USB interrupt wait still linked"
    assert all(final[key] == usb[key] for key in ("task", "request", "target"))
    rtc, = matching(rows, "modeled RTC selector")
    assert rtc["value"] == 0 and rows.index(usb) < rows.index(rtc)


def check_controls(publication: list[dict], rows: list[dict]) -> None:
    for event, field in (
        ("local event reply", "request"),
        ("local event reply", "value"),
        ("single descriptor event transfer", "count"),
        ("provider standard tick wait", "handle"),
        ("xeplat receive posted before switch", "receiver"),
        ("PJFS split destination verified", "second"),
        ("HEALTH waiting at NVDIMM dispatch", "remaining_q32"),
    ):
        i = next(i for i, r in enumerate(rows) if r["event"] == event)
        altered = rows.copy()
        altered[i] = dict(rows[i], **{field: rows[i][field] + 1})
        try:
            check(publication, altered)
        except AssertionError:
            continue
        raise AssertionError(f"Accepted altered {event} field {field}")


if __name__ == "__main__":
    prior = load_rows(PUBLICATION)
    archived = load_rows(EXPECTED)
    observed = after_publication(Path(sys.argv[1]), prior) if len(sys.argv) == 2 else archived
    check(prior, observed)
    assert observed == archived
    check_controls(prior, observed)
    print("Verified four local event replies, three short transfers, PJFS delivery and pending HEALTH timer.")
