# ARM qualification

## Purpose

Establish which behavior comes from stock instructions, which state the emulator supplies and where the two meet.

## Ownership

This directory owns the checkout's ARM harnesses, kernel and peripheral models, staged worker scenarios and isolated C policy runners. The [post-publication replay](../../evidence/lifecycle/README.md) has its own assembled copy of some of these modules.

## Local Contracts

- Preserve pinned stock inputs, task ownership, virtual-to-physical translations, access widths and instruction bounds. Track native return values separately from modeled transport status.
- Separate requested, cached, dispatched and observed PWM. Preserve stock exception precedence and immediate increases when evaluating the hold.
- Treat staged child creation, a seeded worker pass and cold startup as distinct results. Report simulated time separately from board measurements.

## Work Guidance

- For a new mapping, check the owning task, descriptor, backing bounds and permissions. Use existing object and page helpers where possible.
- For a transfer across a switch, check both records, cursors and affected bytes. Distinguish eligibility to run from actual resumption.
- Keep new assumptions visible in traces and compare with an unchanged control. Stop and document unknown semantics that affect qualification.

## Verification

Use the [focused checks](README.md) and `offline/verify-lifecycle.sh` for lifecycle changes. Use `offline/verify-replay.sh --worktree` with the stock ELF for policy and output changes. Include failure, interrupted update and recovery cases where affected.

## Child DOX Index

No child guides.
