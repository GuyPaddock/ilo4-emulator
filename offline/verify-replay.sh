#!/usr/bin/env bash
# Verify a clean extraction of holoshed-replay-complete.zip against a separately
# supplied stock ELF. Set REPLAY_PYTHON to the interpreter containing Unicorn.
set -euo pipefail

worktree=false
if [[ ${1:-} == --worktree ]]; then
    worktree=true
    shift
fi
if [[ $# != 1 ]]; then
    echo "Usage: bash offline/verify-replay.sh [--worktree] /path/to/stock/app.elf" >&2
    exit 2
fi
stock_elf=$(realpath -e -- "$1")
bundle=$(dirname -- "${BASH_SOURCE[0]}")/..
python_bin=$(command -v -- "${REPLAY_PYTHON:-python3}")
python_bin=$(realpath -s -- "$python_bin")
cd -- "$bundle"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
expected=expected
if "$worktree"; then
    # Extract only the recorded oracle. Execute the sources under review.
    unzip -q holoshed-replay-complete.zip 'holoshed-replay/expected/*' 'holoshed-replay/SHA256SUMS' -d "$scratch"
    expected=$scratch/holoshed-replay/expected
    (
        cd "$scratch/holoshed-replay"
        sed -n '/  \.\/expected\//p' SHA256SUMS | sha256sum --quiet --check -
    )
    sed -n '/  \.\/evidence\//p' "$scratch/holoshed-replay/SHA256SUMS" | sha256sum --quiet --check -
else
    sha256sum --quiet --check SHA256SUMS
fi
runner=$scratch/rebounds
cc -std=c11 -O2 -Wall -Wextra -Werror offline/qualification/bounded_rebounds.c -o "$runner"
"$runner" | diff -u "$expected/bounded-rebounds.txt" -
echo "Matched bounded-rebounds"
"$python_bin" -B -m unittest discover -s offline
"$python_bin" -B -m unittest discover -s offline/recovery

compare() {
    local reference=$1
    shift
    "$python_bin" -B "$@" | diff -u "$expected/$reference.txt" -
    echo "Matched $reference"
}

compare hold offline/replay.py
compare dip-timing offline/dip_timing.py
compare stagger offline/stagger.py
compare arm-policy offline/qualification/arm_policy.py
compare stock-tail offline/qualification/stock_tail.py "$stock_elf"
for suite in integration worker_dispatch curve_output rear_fan_handover publication_wait \
             scan_pacing task_timeslice stopped_output output_equivalence issue_reporting \
             scan_history report_task fault_reactions hold_interleavings bounded_output bounded_worker worker_stack; do
    compare "arm-${suite//_/-}" "offline/qualification/$suite.py" "$stock_elf"
done
