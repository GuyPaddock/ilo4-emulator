#!/usr/bin/env bash
# Supply the stock reference separately. Work only on a temporary copy of the emulator.
set -euo pipefail
firmware=$(realpath -e -- "${1:?supply the stock firmware.bin}")
if [[ $(sha256sum < "$firmware" | cut -d ' ' -f1) != 17d8fd850806f8bd6bc288920e3e9d5e88ae3df9dde88bb0cc3e1dccee59fbb9 ]]; then
    echo 'Expected the archived stock CP046020 firmware.bin' >&2
    exit 1
fi
unset PYTHONOPTIMIZE
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if [[ -f reference-source.tar.gz ]]; then
    tar xzf reference-source.tar.gz -C "$scratch"
else
    tar xOf holoshed-post-publication-replay.tar.gz reference-source.tar.gz | tar xz -C "$scratch"
fi
probes=(
    blackbox-reply-replay blackbox-reply-progress blackbox-count-store blackbox-next-pair
    health-send-descriptor blackbox-local-descriptor health-payload-pages health-delivery
    health-return-transfer health-reply-wake post-health-wake-peer uefi-descriptor-transfer
    uefi-store-target uefi-next-row uefi-full-table uefi-delivery health-post-wake
    health-repeat-delivery uefi-return health-persistent-exchanges health-message-content
    health-longer-window health-cold-readings health-cold-semaphores
    health-cold-timer health-retry-clock
)
case ${2:-} in
    '') ;;
    --through-stackvas) probes+=(health-stackvas) ;;
    *) echo 'Expected --through-stackvas or no second argument' >&2; exit 2 ;;
esac
for probe in "${probes[@]}"; do
    patch --quiet --fuzz=0 -d "$scratch" -p1 < "evidence/lifecycle/$probe.diff"
done
log=$scratch/run.log
timeout 320 "${REPLAY_PYTHON:-python3}" -Bu "$scratch/offline/qualification/check_kernel_network_boot.py" \
    "$firmware" eeprom --through-health-network --svcsilo-board-word 0 > "$log" 2>&1 || {
    tail -12 "$log" >&2
    exit 1
}
compare_trace() {
    grep -E "$1" "evidence/lifecycle/$2.log" > "$scratch/expected"
    grep -E "$1" "$log" > "$scratch/actual"
    diff -u "$scratch/expected" "$scratch/actual"
}
compare_trace '^HEALTH_(MESSAGE|COPY_MATCH|REPEAT_DELIVERY|REPLY_WAKE|REPEAT_WAKE) ' health-longer-window
compare_trace '^HEALTH_(READINGS_INITIALIZED|MUTEX_REGISTERED|MUTEX_ACQUIRED) ' health-cold-semaphores
clock_pattern='^(COLD_RESOURCE|HEALTH_WAIT_TARGET|HEALTH_COLD_TIMER|BUSY_BOARD_CLOCK|BUSY_BOARD_RESULT|CLOCK_RELEASE|CLOCK_TRANSFER|HEALTH_RETRY_READY|HEALTH_RETRY_REPLY|RETRY_DISPATCH|REPLY_MAPPING|PJFS_BEFORE_REPOST) '
if [[ ${2:-} == --through-stackvas ]]; then
    grep -E "$clock_pattern" "$log" > "$scratch/clock"
    n=$(wc -l < evidence/lifecycle/health-retry-clock.log)
    head -n "$n" "$scratch/clock" > "$scratch/prefix"
    diff -u evidence/lifecycle/health-retry-clock.log "$scratch/prefix"
    compare_trace '^(STACKVAS_SEND|STACKVAS_HEADER|STACKVAS_HEADER_TAIL|STACKVAS_DELIVERY|PJFS_RECEIVE_RESUMED|PJFS_ACQUIRE|PJFS_NOTICE|QUEUE_REPLY|QUEUE_ALIAS|I2C_CHECK|HEALTH_RETRY_READY|HEALTH_RETRY_REPLY|COLD_RESOURCE|PENDING_DONE|REPLY_SWITCH) ' health-stackvas
else
    compare_trace "$clock_pattern" health-retry-clock
fi
# Check the kernel event stream separately from the diagnostic lines above.
"${REPLAY_PYTHON:-python3}" -B - "$log" "${2:-}" <<'PY'
import json
import sys

with open(sys.argv[1]) as trace:
    rows = [json.loads(line) for line in trace if line.startswith('{"event":')]
lookups = [row for row in rows if row["event"] == "runtime resource lookup reply"]
health = [row for row in lookups if row["partition"] == 8 and row["name"] == "iLOService"]
provider = [row for row in lookups if row["partition"] == 25 and row["name"] == "__ghs_VFSClientConnection"]
extended = sys.argv[2] == "--through-stackvas"
assert (len(health), len(provider)) == ((10, 11) if extended else (7, 8))
for group in (health, provider):
    assert all(row["response_word"] == 138 for row in group)
    assert len({(row["task"], row["descriptor"]) for row in group}) == 1
task = health[0]["task"]
waits = [row for row in rows[rows.index(health[0]):]
         if row["event"] == "native peer timer wait" and row["task"] == task]
assert len(waits) == len(health)
assert all(row["handle"] == 66 and row["remaining_q32"] == 1 << 29 for row in waits)
if extended:
    first = next(i for i, row in enumerate(rows) if row["event"] == "native task switch"
                 and row["partition"] == 12 and (row["handle"], row["operation"]) == (78, 88))
    suffix = rows[first:]
    worker, client = suffix[0]["task"], suffix[0]["next_task"]
    sends = [r for r in suffix if r["event"] == "stackvas filesystem request"]
    assert all(r["task"] == client for r in sends)
    assert [r["command"] for r in sends] == [18, 8, 18, 8, 13, 13, 13, 13, 4]
    assert [r["path"] for r in sends] == ["i:/vol0/cfg", "i:/vol0/cfg/ipv6_et0.bin"] * 2 + [""] * 5
    prepared = [r for r in suffix if r["event"] == "stackvas filesystem reply prepared"]
    assert [r["command"] for r in prepared] == [r["command"] for r in sends[:-1]]
    assert [r["first"] for r in prepared] == [0, 0xffffffff, 0, 0, 16, 4, 4, 379]
    assert [r["third"] for r in prepared] == [0, 2, 0, 0, 0, 0, 0, 0]
    replies = [r for r in suffix if r["event"] == "PJFS client reply completed" and r["task"] == client]
    assert all(r["worker"] == worker and r["status"] == 0 and r["first_bytes"] == 16 for r in replies)
    assert [r["second_bytes"] for r in replies] == [28, 0, 28, 0, 0, 0, 0, 0]
    assert any(r["event"] == "STACKVAS command 4 delivered" and r["task"] == client
               and r["worker"] == worker for r in suffix)
    print("Matched eight PJFS replies and delivery of the split STACKVAS command 4 header.")
else:
    last = rows[-1]
    assert last["event"] == "native task switch" and last["partition"] == 12
    assert (last["handle"], last["operation"], last["state"]) == (78, 88, 0)
print(f"Reproduced {len(health) - 1} HEALTH retries, {len(provider)} svcsILO filesystem lookups and PJFS preemption.")
PY
