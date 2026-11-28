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
for probe in exploratory-blackbox-replay post-publication-clock-probe post-publication-rdp-probe; do
    patch --quiet --fuzz=0 --directory="$scratch" -p1 < "evidence/lifecycle/$probe.diff"
done
status=0
timeout 210 "${REPLAY_PYTHON:-python3}" -Bu "$scratch/offline/qualification/check_kernel_network_boot.py" \
    "$firmware" eeprom --through-health-network --svcsilo-board-word 0 > "$scratch/run.log" 2>&1 || status=$?
if [[ $status != 1 ]]; then
    tail -20 "$scratch/run.log" >&2
    exit 1
fi
awk '/^(RDP_NATIVE_REPLY|RDP_REPLY_DATA|RDP_CONFIG_PATH|RDP_SEND_BYTES|RDP_MAP_OBJECTS|RDP_WRITE_FAULT|RDP_QUEUE_REGISTRATION|RDP_QUEUE_REPLY|I2C_CLASS_WAIT|RDP_KERNEL_MAP|RDP_MAP_WITNESS|HEALTH_ACQUIRED_BLACKBOX) / || /^AssertionError$/ || /^unicorn[.]unicorn_py3[.]unicorn[.]UcError:/ {print} /^    assert |^    raise / {assertion=$0} END {print assertion}' \
    "$scratch/run.log" > "$scratch/observed"
diff -u evidence/lifecycle/post-publication-rdp.log "$scratch/observed"
echo 'Reproduced the RDP startup filesystem exchanges and the replay boundary.'
