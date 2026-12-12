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
patch --quiet --fuzz=0 -d "$scratch" -p1 < evidence/lifecycle/blackbox-reply-replay.diff
status=0
timeout 220 "${REPLAY_PYTHON:-python3}" -Bu "$scratch/offline/qualification/check_kernel_network_boot.py" \
    "$firmware" eeprom --through-health-network --svcsilo-board-word 0 > "$scratch/run.log" 2>&1 || status=$?
[[ $status == 1 ]]
grep -Fxq 'unicorn.unicorn_py3.unicorn.UcError: Invalid memory write (UC_ERR_WRITE_UNMAPPED)' "$scratch/run.log"
grep -E '^(HEALTH_BLACKBOX_QUEUE |BLACKBOX_COPY_RECORD |BLACKBOX_REPLY_ROWS |MAPPING_CONTEXT 34 .*200b3040)' "$scratch/run.log" > "$scratch/observed"
diff -u evidence/lifecycle/blackbox-reply-rows.log "$scratch/observed"
echo 'Reproduced the paired BLACKBOX descriptor and first reply-write boundary.'
