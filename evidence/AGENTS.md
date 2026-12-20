# Evidence handling

## Purpose

Keep observed server behavior, simulated output and reference inventories traceable to their sources.

## Ownership

This directory owns [measurement files and expected results](README.md), the two tracked diagnostic tables under `approved-ilo-reset/` and the integrity baselines. The lifecycle subtree owns its own executable replay differences and traces.

## Local Contracts

- Preserve original measurements, units, timestamp ordering and per-fan sample times. Label derived data and synthetic scenarios separately.
- Keep raw inventories, management transcripts and unreviewed captures local. Respect the root ignore rules. Review specific paths before staging.
- A historical capture or directory name grants no authorization for a new reset or live measurement.

## Work Guidance

Trace a changed fixture to its producer and consumers. Explain any intended difference before replacing expected results. Keep the source manifest separate from the inputs required for an independent checkout.

## Verification

Run `sha256sum -c evidence/lifecycle/inputs.sha256` from the root for shared fixtures. Use the [offline runners](../offline/README.md) that consume the affected data. Check the staged file list for unintended captures.

## Child DOX Index

- [lifecycle/AGENTS.md](lifecycle/AGENTS.md) covers startup traces, checkpoint reports, ordered diffs and their checks.
