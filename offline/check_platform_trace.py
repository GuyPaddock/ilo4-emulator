"""Verify the HEALTH configuration sweep and conditional cold continuations."""

import gzip
import hashlib
import json
from pathlib import Path
import sys

DIRECTORY = Path(__file__).resolve().parents[1] / "evidence" / "lifecycle"
EXPECTED = DIRECTORY / "health-platform-record.ndjson.gz"
CHECKPOINT = "exploratory fan checkpoint"
CALL = "exploratory platform call"


def read_log(path):
    """Separate forked continuations from the single parent execution."""
    controls = []
    cold = []
    route = []
    with path.open() as trace:
        for line in trace:
            if line.startswith("PLATFORM_CASE "):
                controls.append(json.loads(line.split(" ", 1)[1]))
            elif line.startswith('{"event":'):
                cold.append(line)
            elif line.startswith("HEALTH_ROUTE "):
                route.append(line)
    baseline = (DIRECTORY / "health-fan-route.log").read_text().splitlines(keepends=True)
    assert route[:5] == baseline[:5]
    assert [rows[-1]["case"] for rows in controls] == [*range(256), "blank", "apm"]
    # The checkpoint starts on the verified resumption immediately before the first platform call.
    first = next(i for i, line in enumerate(cold) if f'"{CALL}"' in line) - 1
    assert first > 0
    prefix = hashlib.sha256("".join(cold[:first]).encode()).hexdigest()
    parent = [json.loads(line) for line in cold[first:]]
    assert parent[-1]["case"] == "asm" and parent[0] == controls[0][0]
    return [dict(count=first, sha256=prefix), *controls, parent]


def check_case(rows):
    end = rows[-1]
    assert end["event"] == CHECKPOINT
    task, case = end["task"], end["case"]
    assert rows[0]["task"] == task and rows[0]["partition"] == 8
    calls = [r for r in rows if r["event"] == CALL and r["task"] == task]
    reads = [(r["offset"], r["byte"]) for r in calls if r["command"] == 7]
    writes = [(r["offset"], r["byte"]) for r in calls if r["command"] == 8]
    init, = [r for r in rows if r["event"] == "HEALTH fan initializer reached"]
    locks, = [r for r in rows if r["event"] == "HEALTH fan semaphores"]
    assert init["pc"] == 0x15580 and locks["pc"] == 0x64484 and locks["platform"] == 0x18f000
    assert rows.index(init) < rows.index(locks)
    replies = [r for r in rows if r["event"] == "initial task supervisor reply" and r["partition"] == 8]
    allocations = [r for r in replies if r["operation"] == 93]
    assert [r["status"] for r in allocations] == [0, 0, 0]
    assert [r["r3"] for r in allocations] == locks["handles"]
    assert rows.index(init) < rows.index(allocations[0]) < rows.index(allocations[-1]) < rows.index(locks)
    assert end["fan"] == locks["fan"] == locks["handles"][2]
    counters = [(r["pc"], r["value"]) for r in rows if r["event"] == "HEALTH counter word"]
    assert counters == [(0x9b848, 8477042), (0x9b84c, 0)]
    lookups = [(r["name"], r["response_word"]) for r in rows if r["event"] == "runtime resource lookup reply"]
    if isinstance(case, int):
        assert reads[:4] == list(enumerate(b"APM" + bytes([case]), 32))
        flags = case
        changes = []
        if flags & 4:
            flags = flags & ~4 | 1
            changes.append((35, flags))
        if flags & 8:
            flags &= ~9
            changes.append((35, flags))
        assert writes == changes and flags == init["flags"], (case, writes, flags)
        assert end["fan"] == (88 if changes else 87) and not end["held"]
        assert lookups == [("IODKCFG", 0)] + ([("MRFYIRAM", 0)] if changes else []) + [("pmci_device_service", 138)]
        assert rows[-2]["event"] == "native peer timer wait" and rows[-2]["handle"] == 66
        assert rows[-2]["remaining_q32"] == 1 << 29
        return
    assert init["flags"] == 0 and end["held"] and end["fan"] == 87
    if case == "blank":
        assert reads[:3] == [(32, 0), (33, 0), (34, 0)] and writes == list(enumerate(b"APM\0", 32))
        reads = reads[3:]
    else:
        assert not writes
    assert reads and reads == list(enumerate(b"APM\0", 32)) * (len(reads) // 4)
    assert [(r["index"], r["status"]) for r in rows if r["event"] == "exploratory PMCI lookup"] == [
        (i, 127) for i in range(1, 17)]
    assert [(r["handle"], r["status"]) for r in replies if r["operation"] == 153] == [(85, 0), (87, 0), (86, 0)]
    sample, = [r for r in rows if r["event"] == "HEALTH locked platform read"]
    assert (sample["local"], sample["value"]) == (0x190f50, 0)
    requests = [i for i, r in enumerate(rows) if r["event"] == "HEALTH UEFI delivery"]
    reply, = [i for i, r in enumerate(rows) if r["event"] == "UEFI response copied"]
    assert len(requests) == 2 and requests[0] < reply < requests[1] and rows[reply]["length"] == 152
    dep, = [r for r in rows if r["event"] == "UEFI platform dependency"]
    assert rows.index(dep) > requests[1] and (dep["command"], dep["offset"]) == (5, 80)
    assert lookups[:3] == [("IODKCFG", 0), ("uefi_api", 0), ("BB_VCOM_MSG_Q", 138)]
    if case == "asm":
        assert lookups[3:] == [("SpiService", 0)] and rows[-2]["name"] == "SpiService"
        assert rows[rows.index(dep) + 1]["command"] == 5
    else:
        assert lookups[3:] == [("iLOService", 138)]
        assert rows[-2]["event"] == "native peer timer wait" and rows[-2]["handle"] == 82
        assert rows[-2]["remaining_q32"] == 1 << 29


def main():
    with gzip.open(EXPECTED, "rt") as stream:
        reference = [json.loads(line) for line in stream]
    data = read_log(Path(sys.argv[1])) if len(sys.argv) == 2 else reference
    assert data[0] == reference[0] and len(data) == len(reference) == 260
    assert [rows[-1]["case"] for rows in data[1:]] == [*range(256), "blank", "apm", "asm"]
    for rows, expected in zip(data[1:], reference[1:], strict=True):
        check_case(rows)
        assert rows == expected, rows[-1]["case"]
    print(f"Matched {data[0]['count']} common events, all 256 flag cases and three platform continuations.")


if __name__ == "__main__":
    main()
