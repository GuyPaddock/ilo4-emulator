#!/usr/bin/env bash
set -euo pipefail
firmware=$(realpath -e -- "${1:?supply the stock firmware.bin}")
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if [[ -f reference-source.tar.gz ]]; then
    tar xzf reference-source.tar.gz -C "$scratch"
else
    tar xOf holoshed-post-publication-replay.tar.gz reference-source.tar.gz | tar xz -C "$scratch"
fi
for probe in blackbox-reply-replay blackbox-reply-progress blackbox-count-store blackbox-next-pair \
        health-send-descriptor blackbox-local-descriptor health-payload-pages health-delivery \
        health-return-transfer health-reply-wake; do
    patch --quiet --fuzz=0 -d "$scratch" -p1 < "evidence/lifecycle/$probe.diff"
done
status=0
timeout 220 "${REPLAY_PYTHON:-python3}" -Bu "$scratch/offline/qualification/check_kernel_network_boot.py" \
    "$firmware" eeprom --through-health-network --svcsilo-board-word 0 > "$scratch/run.log" 2>&1 || status=$?
if [[ $status != 1 ]]; then
    tail -20 "$scratch/run.log" >&2
    exit 1
fi
grep -Fxq 'unicorn.unicorn_py3.unicorn.UcError: Invalid memory read (UC_ERR_READ_UNMAPPED)' "$scratch/run.log"
awk '/^HEALTH_COPY_MATCH /{seen=1} seen && /^(HEALTH_COPY_MATCH|BLACKBOX_RETURN_DESCRIPTOR|HEALTH_RETURN_TARGET|BLACKBOX_REPLY_BYTES|BLACKBOX_RECORDED_COUNT|BLACKBOX_REPLY_TOTAL) /' \
    "$scratch/run.log" > "$scratch/transfer"
diff -u evidence/lifecycle/health-return-transfer.log "$scratch/transfer"
awk '/^HEALTH_REPLY_WAKE /{seen=1} seen && /^(HEALTH_REPLY_WAKE|BLACKBOX_REPLY_TOTAL|MAPPING_CONTEXT|RDP_MAP_WITNESS) /' \
    "$scratch/run.log" > "$scratch/wake"
diff -u evidence/lifecycle/health-reply-wake.log "$scratch/wake"
echo 'Reproduced HEALTH request delivery, reply, wake, and the subsequent partition 18 stop.'
