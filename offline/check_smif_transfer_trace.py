"""Follow command 2 from the posted SMIF receive to HEALTH's suspended interface child."""

import json
from pathlib import Path
import sys

from check_whea_trace import EXPECTED as WHEA, HANDLER, LOOKUP, RESUME, SUPERVISOR, SWITCH, load_rows, matching, single

EXPECTED = WHEA.with_name("smif-transfer.ndjson.gz")
PREVIEW = WHEA.with_name("smif-queue-preview.ndjson")
Rows = list[dict]


def check_preview(rows: Rows, posted: dict, calls: Rows, delivered: Rows) -> None:
    """Compare the two overlapping requests with the earlier, shorter development trace."""
    preview = [json.loads(line) for line in PREVIEW.read_text().splitlines()]
    direct = single(preview, "preview first SMIF request")
    waiting = single(preview, "preview HEALTH request queued")
    assert direct["worker"] == posted["task"] and direct["rx"] == posted["request"]
    assert direct["tx"] == delivered[0]["request"] and direct["sender"] == calls[0]["task"]
    assert waiting["server"] == posted["peer"] and waiting["request"] == delivered[1]["request"]
    assert waiting["local"] == calls[1]["descriptor"] and calls[1]["digest"] == waiting["sha256"]
    for call, fields in zip(calls[:2], [direct["source_fields"], waiting["fields"]], strict=True):
        assert fields == [0, 256, 0, 0, 65, call["input"], 3148, 0, 145, call["output"], 392, 0]
    mapping = single(rows, "SMIF peer pages", operation=152)
    assert direct["destination"] == mapping["prefix"] + posted["descriptor"]
    assert mapping["pages"] == [[p["address"] - mapping["prefix"], p["physical"]] for p in direct["pages"]]


def check(rows: Rows) -> None:
    posted = single(load_rows(HANDLER), "SMIF receive posted")
    previous = load_rows(WHEA)[-1]["events"]
    bindings = [r for r in matching(previous + rows, LOOKUP, name="smif_service") if r["response_word"] == 0]
    assert [r["partition"] for r in bindings] == [7, 8, 34] and bindings[1] == previous[-1]
    assert len({r["target"] for r in bindings}) == 1
    check_calls(rows, posted, bindings, populated=False)


def check_calls(rows: Rows, posted: dict, bindings: Rows, *, populated: bool) -> None:
    """Match direct and queued requests to the selected channels and caller resumes.

    Args:
        rows: Command observations ending at the suspended HEALTH child.
        posted: Service receive that preceded the first call.
        bindings: Ordered successful SMIF directory replies.
        populated: Select the two-client schedule without the extra BLACKBOX call.
    """
    worker = posted["task"]
    positions = {id(r): i for i, r in enumerate(rows)}

    def ordered(*sequence: dict) -> None:
        places = [positions[id(r)] for r in sequence]
        assert sorted(set(places)) == places

    calls = matching(rows, "SMIF command submitted")
    delivered = matching(rows, "SMIF delivered")
    waiting = matching(rows, "SMIF queued")
    replies = matching(rows, "SMIF reply delivered")
    resumes = matching(rows, "SMIF client resumed")
    names = ["embmedia_service", "eh_intf_daemon"]
    if not populated:
        names.append("bb_chif_service")
    assert [r["name"] for r in calls] == names
    assert len(delivered) == len(names) and len(replies) == len(resumes) == 2
    assert [r["depth"] for r in waiting] == list(range(1, len(names)))
    assert all(r["server"] == posted["peer"] and r["head"] == delivered[1]["request"] for r in waiting)
    peer_maps = matching(rows, "SMIF peer pages")
    operations = [152, 66, 59, 66]
    if populated:
        ordered(calls[0], delivered[0], calls[1], waiting[0], replies[0], delivered[1], resumes[0],
                replies[1], resumes[1])
    else:
        check_preview(rows, posted, calls, delivered)
        ordered(calls[0], delivered[0], calls[1], waiting[0], calls[2], waiting[1], replies[0],
                delivered[1], resumes[0], replies[1], delivered[2], resumes[1])
        operations.append(59)
    assert [r["operation"] for r in peer_maps] == operations
    assert [r["task"] for r in peer_maps] == [calls[0]["task"]] + [worker] * (len(operations) - 1)
    request_pages = peer_maps[0]["pages"]
    start = posted["buffer"] & ~4095
    assert [p[0] for p in request_pages] == [start, start + 4096]
    assert len({p[1] for p in request_pages}) == 2
    reply_page, = peer_maps[1]["pages"]
    assert reply_page[0] == calls[0]["output"] & ~4095
    for mapping, source in zip(peer_maps[2:], [bindings[1], *bindings[1:]], strict=True):
        assert mapping["pages"] == [[source["cursor"] & ~4095, source["second_page"]]]
    selected = matching(rows, "SMIF channel selected")
    pages = matching(rows, "SMIF channel page initialized")
    assert len({p["physical"] for p in pages}) == len(names)
    assert [s["slot"] for s in selected] == [0x9398C + 76 * i for i in range(1, len(names) + 1)]
    assert [s["channel"] for s in selected] == [18, 16, 17][:len(names)]
    for i, (binding, call, copy, slot, page) in enumerate(zip(bindings, calls, delivered, selected, pages, strict=True)):
        task = binding["task"]
        assert (call["task"], call["handle"]) == (task, binding["handle"])
        assert (call["command"], call["length"], call["capacity"]) == (2, 3148, 392)
        assert copy["digest"] == call["digest"] and copy["lengths"] == [2932, 216]
        assert (copy["worker"], copy["receive"], copy["buffer"], copy["length"]) == (
            worker, posted["request"], posted["buffer"], posted["capacity"])
        for event in [copy] + ([waiting[i-1]] if i else []) + ([replies[i], resumes[i]] if i < 2 else []):
            assert event["task"] == task and event["handle"] == call["handle"]
            assert event["name"] == call["name"] and event["request"] == copy["request"]
        switch = single(rows, SWITCH, task=task, handle=call["handle"], operation=152)
        assert (switch["state"], switch["priority"]) == (21, 127)
        assert (slot["task"], slot["client"], slot["name"]) == (worker, task, call["name"])
        code = matching(rows, "SMIF service instruction", task=worker, client=task)
        assert [e["pc"] for e in code] == [0x2A244, 0x2A2A8, 0x10674] + ([0x2A2C4] if i < 2 else [])
        assert code[0]["r0"] == posted["buffer"] and code[1]["r0"] == 2
        setup = matching(rows[positions[id(code[2])]:positions[id(page)]], SUPERVISOR, partition=11)
        allocations = [e for e in setup if e["operation"] in (19, 93, 85) and e["status"] == 0]
        assert [e["operation"] for e in allocations] == [19, 93, 85]
        assert page["allocations"] == [e["r3"] for e in allocations]
        name = f'CHIF_SVC_MSGQ_{slot["channel"]}'
        removal = single(rows, "service name removal reply", task=worker, name=name)
        assert removal["response_word"] == 138
        ordered(call, switch, copy, *code[:2], slot, code[2], page, removal)
        if i == 2:
            assert not matching(rows, "service queue registration submitted", name=name)
            continue
        offer = single(rows, "service queue registration submitted", task=worker, name=name)
        accepted = single(rows, "service queue registration reply", task=worker, name=name)
        assert page["allocations"] == [offer["source"], offer["mutex"], offer["ready"]]
        assert accepted["response_word"] == code[-1]["r0"] == 0
        assert accepted["cursor"] == offer["descriptor"] + 64
        reply, resume = replies[i], resumes[i]
        assert (reply["worker"], reply["receive"], reply["length"]) == (worker, posted["request"], 392)
        assert reply["words"][0] == 2 and reply["words"][2] == 0 and reply["digest"] == resume["digest"]
        selected_task = rows[positions[id(resume)] - 1]
        assert selected_task["event"] == RESUME and selected_task["task"] == task
        assert selected_task["prefix"] == resume["prefix"] and selected_task["entry"] == switch["resume"]
        ordered(removal, offer, accepted, code[-1], peer_maps[1 + 2*i], reply, selected_task, resume)
    check_child(rows[positions[id(resumes[1])] + 1:], calls[1]["task"])


def check_child(rows: Rows, parent: int) -> None:
    first, last = rows[0], rows[-1]
    assert first["event"] == "HEALTH event client instruction" and first["pc"] == 0x1780A28 and first["r0"] == 0
    assert first["task"] == parent == last["task"]
    assert last["event"] == "HEALTH interface handoff pending" and last["name"] == "eh_intf_servicer"
    assert len({parent, last["child"], last["handler"]}) == 3
    assert (last["entry"], last["state"], last["stack"]) == (0x2A480, 4, [0x2000, 0x3EC4])
    assert len(set(last["frames"])) == 2 and all(f % 4096 == 0 for f in last["frames"])
    assert (last["handle"], last["operation"]) == (46, 152)
    assert [r[0] for r in last["rows"]] == [0, 3, 3, 3, 3, 67, 128]
    ops = matching(rows, SUPERVISOR, partition=8)
    assert [(e["operation"], e["handle"], e["r3"], e["status"]) for e in ops if e["operation"] in (21, 24, 54)] == [
        (21, 109, 106, 0), (21, 110, 107, 0), (24, 1, last["rows"][1][1], 0)]
    assert [r[1] for r in last["rows"][1:5]] == [111, 1, 113, 115]
    assert [e["r3"] for e in ops if e["operation"] == 58 and e["status"] == 0] == [113, 115]


def controls(rows: Rows) -> int:
    mutations = (
        ("SMIF command submitted", "command", 3), ("SMIF delivered", "digest", ""),
        ("SMIF delivered", "receive", 0), ("SMIF delivered", "lengths", [3148]),
        ("SMIF queued", "head", 0), ("SMIF queued", "depth", 0), ("SMIF peer pages", "pages", []),
        ("SMIF service instruction", "pc", 0), ("SMIF channel selected", "channel", 19),
        ("SMIF channel page initialized", "allocations", []), ("service queue registration submitted", "mutex", 0),
        ("service queue registration reply", "response_word", 138), ("SMIF reply delivered", "length", 391),
        ("SMIF reply delivered", "words", [2, 0, 1, 0]), ("SMIF client resumed", "digest", ""),
        ("HEALTH interface handoff pending", "state", 0), ("HEALTH interface handoff pending", "frames", [0, 0]),
    )
    def reject(changed: Rows) -> None:
        try:
            check(changed)
        except AssertionError:
            return
        raise AssertionError("changed transfer accepted")

    for label, key, value in mutations:
        changed = rows.copy()
        index = max(i for i, r in enumerate(rows) if r["event"] == label)
        assert rows[index][key] != value
        changed[index] = dict(rows[index], **{key: value})
        reject(changed)
    changed = rows.copy()
    a, b = [i for i, r in enumerate(rows) if r["event"] == "SMIF reply delivered"]
    changed[a], changed[b] = changed[b], changed[a]
    reject(changed)
    return len(mutations) + 1


if __name__ == "__main__":
    assert __debug__ and len(sys.argv) in (1, 2)
    archive = load_rows(EXPECTED)
    actual = archive
    if len(sys.argv) == 2:
        with Path(sys.argv[1]).open() as stream:
            actual, = (json.loads(line.split(" ", 1)[1]) for line in stream if line.startswith("SMIF_TRANSFER "))
    check(actual)
    count = controls(actual)
    assert actual == archive
    print(f"Verified {len(actual)} events through HEALTH interface task creation and {count} negative controls.")
