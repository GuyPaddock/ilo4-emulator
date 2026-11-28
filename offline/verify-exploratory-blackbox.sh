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
patch --quiet --fuzz=0 --directory="$scratch" -p1 < evidence/lifecycle/exploratory-blackbox-replay.diff
"${REPLAY_PYTHON:-python3}" -B "$scratch/offline/qualification/check_kernel_network_boot.py" \
    "$firmware" eeprom --through-health-network --svcsilo-board-word 0 > "$scratch/boot.ndjson"
awk '/"name": "BLACKBOX"/' "$scratch/boot.ndjson" > "$scratch/registration.ndjson"
cmp evidence/lifecycle/exploratory-blackbox-registration.ndjson "$scratch/registration.ndjson"
tail -1 "$scratch/boot.ndjson" | grep -F '"event": "UEFI worker waiting after BLACKBOX registration"'
