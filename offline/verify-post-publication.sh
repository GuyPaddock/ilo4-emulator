#!/usr/bin/env bash
set -euo pipefail
firmware=$(realpath -e -- "${1:?supply the archived stock firmware.bin}")
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if [[ -f reference-source.tar.gz ]]; then
    tar -xzf reference-source.tar.gz -C "$scratch"
else
    git archive 9f97945b86b9c67bb98773bba0f43f06e7154bca offline | tar -x -C "$scratch"
fi
for probe in exploratory-blackbox-replay post-publication-{descriptor,queue,i2c,suspend}-probe; do
    patch --quiet --fuzz=0 --directory="$scratch" -p1 < "evidence/lifecycle/$probe.diff"
done
status=0
timeout 240 "${REPLAY_PYTHON:-python3}" -Bu "$scratch/offline/qualification/check_kernel_network_boot.py" \
    "$firmware" eeprom --through-health-network --svcsilo-board-word 0 > "$scratch/run.log" 2>&1 || status=$?
if [[ $status != 1 ]]; then
    tail -20 "$scratch/run.log" >&2
    exit 1
fi
grep -E '^(RDP_SEND_DATA|RDP_QUEUED|I2C_HANDOFF|I2C_IPC_WAIT|SELF_SUSPEND|AssertionError$)|^    assert word\(task \+ 0x1ec\) <= local <= word\(task \+ 0x1f0\) - 48' "$scratch/run.log" > "$scratch/observed"
diff -u evidence/lifecycle/post-publication-suspend.log "$scratch/observed"
echo 'Reproduced the three native self-suspensions and the unsupported descriptor boundary.'
