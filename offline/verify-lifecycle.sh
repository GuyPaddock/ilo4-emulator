#!/usr/bin/env bash
set -euo pipefail
elf=$(realpath -e -- "${1:?supply the archived stock application ELF}")
cd "$(dirname "$0")/.."
python_bin=${REPLAY_PYTHON:-python3}
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
sha256sum --quiet --check evidence/lifecycle/inputs.sha256
"$python_bin" -B offline/qualification/check_startup_child.py "$elf"
"$python_bin" -B offline/qualification/check_initial_stack.py "$elf" > "$scratch/initial-stack.json"
diff -u evidence/lifecycle/initial-stack.json "$scratch/initial-stack.json"
for scenario in startup startup-error startup-tags startup-cpu startup-region-accepted startup-region-error startup-clocks startup-file-absent startup-child startup-transfer startup-name startup-name-absent startup-priority-127 startup-priority-255 startup-timer startup-first-packet startup-boot-stack constructor sync-child workers fault; do
    mode=$scenario
    args=()
    if [[ $scenario == fault ]]; then
        mode=workers
        args=(--fault)
    fi
    trace=(peripheral)
    if [[ $mode != workers ]]; then
        trace=(instruction task kernel)
    fi
    for repeat in 1 2; do
        target="$scratch/$scenario-$repeat"
        "$python_bin" -B offline/qualification/health_lifecycle.py "$mode" "${args[@]}" --trace "${trace[@]}" --elf "$elf" --out "$target"
        if [[ $mode != workers ]]; then
            gzip -dc "evidence/lifecycle/$scenario.ndjson.gz" | cmp - "$target/events.ndjson"
        fi
        diff -u "evidence/lifecycle/$scenario.json" "$target/summary.json"
    done
    cmp "$scratch/$scenario-1/events.ndjson" "$scratch/$scenario-2/events.ndjson"
    echo "Matched $scenario"
done
