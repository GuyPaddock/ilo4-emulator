#!/usr/bin/env bash
set -euo pipefail
elf=$(realpath -e -- "${1:?supply the archived stock application ELF}")
cd "$(dirname "$0")/.."
python_bin=${REPLAY_PYTHON:-python3}
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
sha256sum --quiet --check evidence/lifecycle/inputs.sha256
for scenario in startup workers fault; do
    mode=$scenario
    args=()
    if [[ $scenario == fault ]]; then
        mode=workers
        args=(--fault)
    fi
    for repeat in 1 2; do
        target="$scratch/$scenario-$repeat"
        "$python_bin" -B offline/qualification/health_lifecycle.py "$mode" "${args[@]}" --trace peripheral --elf "$elf" --out "$target"
        diff -u "evidence/lifecycle/$scenario.json" "$target/summary.json"
    done
    cmp "$scratch/$scenario-1/events.ndjson" "$scratch/$scenario-2/events.ndjson"
    echo "Matched $scenario"
done
