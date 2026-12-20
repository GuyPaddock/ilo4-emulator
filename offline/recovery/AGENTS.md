# Reference integrity

## Purpose

Verify the identity and consistency of offline firmware inputs without executing candidate code.

## Ownership

This directory owns the file parser, digest and range checks, CLI and synthetic tests. [Evidence](../../evidence/AGENTS.md) owns the recorded baseline. The root owns the recovery assessment.

## Local Contracts

- Keep file roles, trusted digests, size bounds and permitted offsets independent of candidate metadata. Reject unknown references and unapproved differences.
- Keep packed-image approval, ELF approval and decoded payload equality separate. File comparisons cannot establish vendor acceptance or successful recovery.
- Do not expand approved spans or replace trusted hashes to clear a failed check.

## Work Guidance

Use synthetic buffers for boundary and rejection cases. Keep original installers and images outside Git. Diagnose mismatches before changing any reference data.

## Verification

Run `python3 -B -m unittest discover -s offline/recovery` from the root. When the stock files are available, compare the [reference inventory](README.md) with the tracked baseline.

## Child DOX Index

No child guides.
