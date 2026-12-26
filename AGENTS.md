# DL380 Gen9 project instructions

## Purpose

Develop reproducible offline iLO 4 v2.77 emulation for the DL380 Gen9. Preserve continuous HEALTH startup through the [scheduled thermal waits and continued fan retries](evidence/lifecycle/worker-delays.md). The current priority is progressing from the fan worker to the first PWM dispatch with grounded platform data. Keep the five-second hold a separate comparison until integration is qualified.

## Ownership

This root owns project direction, cross-cutting rules, top-level reports and reproduction bundles. See [README.md](README.md) for entry points, [emulation-mission.md](emulation-mission.md) for scope and [health-lifecycle.md](health-lifecycle.md) for execution coverage.

## Documentation workflow

This project follows [DOX](https://github.com/agent0ai/dox). Apply this workflow to every edit.

1. In the current session, read this file and identify all target paths. Follow the child indexes down each path and read every applicable AGENTS.md before editing.
2. Apply parent rules throughout their subtrees. Use the nearest guide for local details. Local instructions cannot weaken this workflow.
3. Before finishing, revisit every changed path. Update the closest guide for changes to ownership, contracts, inputs, outputs, permissions, workflows or enduring preferences. Propagate effects to parents and children, correct stale text and refresh direct child indexes.
4. Add a guide when a directory gains distinct responsibilities. Use Purpose, Ownership, Local Contracts, Work Guidance, Verification and Child DOX Index in that order. Keep guidance specific to existing practice and checks.
5. Run relevant checks. Report what was verified, any limitations and why related guides were left unchanged when that matters. A change with no effect on a contract can leave its guide intact.

## Project rules and user preferences

- Keep work offline unless separately authorized. Do not contact the server, change cooling or power settings, run live loads, modify firmware or produce deployable images as part of emulation.
- Distinguish verified execution, modeled inputs and exploratory assumptions. Keep staged worker results separate from continuous startup. Never infer unused code or hardware safety from missing trace coverage.
- Preserve reference files and tracked evidence. Keep local inputs and reusable dependencies in the ignored `.replay-cache/`. Use temporary directories for disposable runs and remove them when finished.
- Use focused Conventional Commits with an imperative summary and separate paragraphs for the change and its rationale. Prefer the existing `emulation` scope for emulator work.
- Keep durable guidance here and in child guides. When using MemPalace, use diaries for fine-grained progress, the knowledge graph for lasting relationships and drawers for longer designs. Omit commit IDs from drawers and the knowledge graph.

## Verification

Check relative links and child indexes for documentation edits. Review `git status --short` and `git diff --cached --check` before committing. For replay changes, follow the applicable child verification and check the affected reproduction bundle from a clean extraction.

## Child DOX Index

- [offline/AGENTS.md](offline/AGENTS.md) owns runners, emulator extensions, analysis and the qualification and integrity subtrees.
- [evidence/AGENTS.md](evidence/AGENTS.md) owns capture provenance, privacy, expected results and the lifecycle artifact subtree.
