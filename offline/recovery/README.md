# Offline reference integrity

[firmware_integrity.py](firmware_integrity.py) checks local files by content. It reads the stock package, update image and decoded application ELF without running the installer or connecting to iLO.

## Check the reference set

Run from the repository root with the three files in the [local cache](../README.md). A successful comparison with the [baseline](../../evidence/ilo277-boot-baseline.json) produces no diff.

```sh
set -o pipefail
python3 -B offline/recovery/firmware_integrity.py verify-reference \
  .replay-cache/CP046020.scexe .replay-cache/ilo4_277.bin .replay-cache/app.elf \
  | diff -u evidence/ilo277-boot-baseline.json -
```

For a check without stock files, run `python3 -B -m unittest discover -s offline/recovery`. The tests use synthetic buffers.

## Interpret the result

- `inventory` describes the pinned image. `verify-reference` also checks the package and the decoded application against the supplied ELF.
- `compare` checks a candidate file against its reference. `audit-pair` checks that a packed image and supplied ELF agree and separately reports byte approval.
- The current approval list is empty. A match establishes file identity within the check's scope. It gives no assurance that a machine can recover from an application hang.

See the [integrity assessment](../../boot-flash-recovery-integrity.md) and [recovery decision tree](../../holoshed-recovery-decision-tree.md) for the hardware limitations.
