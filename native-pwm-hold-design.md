# HoloShed iLO 4 v2.77 downward PWM hold

**For the five-second acoustic target, carry forward a five-second monotonic hold evaluated only on ordinary controller passes.** In the passive trace it removed six of nine transitions per fan under both plausible pass periods tested. A one-pass hold did that only on the slower grid. Neither result measures fan noise or establishes the actual native pass period. This is an offline design for physical fans 4–6 on the DL380 Gen9.

The current compiled policy and its timing bounds are recorded in the engineering status. On two variable-cadence schedules consistent with the same readings, SGEMM can yield five or seven transitions per rear fan, and Qwen can yield one or three. The normal-output table below describes the earlier model. [Compiled policy and timing evidence](PROGRESS.md#what-the-captured-pwm-timing-can-establish)

## Timing evidence

The normal firmware loop waits for a semaphore, processes temperatures, runs thermal algorithms, selects fan groups, processes PWMs, releases the semaphore and sleeps. The v2.77 image initializes the sleep field to two seconds. The loop multiplies that field by one million for a microsecond sleep. The CLI's missing-argument fallback writes three seconds. Bare `fan rate` is a setter. The active sleep field was not captured on HoloShed. Actual start-to-start time includes work, waits, scheduling and sleep. Blocking sensor acquisition or retries can lengthen the pass. An independently refreshed sensor can return the same value on multiple passes. Host utilization is not a measurement of BMC processing time. [Native loop disassembly](/tmp/holoshed-m40-test-z8tWw9vh/health.s:42253)

For each fan, a changed reading gives a time bracket from its last old read to its first new read. I searched periods from 4.500 to 6.500 seconds at 1 ms spacing. A period qualifies if a constant grid intersects every edge bracket on each of the three fans. Each fan can have its own phase to allow for sequential processing and publication. These are **compatible output periods within the search band**, with no statistical confidence interpretation. The passive timestamps are host read midpoints. The GPU collector timestamped read completion. Neither timestamps the internal register write.

| Existing capture | Reads / visible changes on fan 4 | Common compatible periods for fans 4–6 |
|---|---:|---|
| Passive, 180 s | 181 / 9 | 5.419–5.429 s. A 2.710 s grid also fits every channel. |
| SGEMM load, 264 s to stop | 132 / 7 | 5.359–5.367 s. A 2.710 s grid also fits. |
| Qwen inference, 300 s | 150 / 3 | 5.006–6.500 s within the search band. Three changes give little leverage. |
| SGEMM pre-load baseline | 150 / 10 | No exact constant grid in the band. Extending each edge bracket by 0.25 s at either end admits 5.410–5.503 s. |
| Qwen cooldown | 300 / 17 | No exact constant grid in the band. The same sensitivity check admits 5.421–5.434 s. |

The exact slower-grid fits differ by about 0.06 s between the passive and SGEMM captures. The edge data cannot separate a change in pass duration from publication jitter, channel sampling, or missed changes. In particular, **a grid with half the period includes every tick of the slower grid**. An unchanged output between two changes provides no evidence about which intervening ticks executed. The 20-second GPU pulse produced zero rear-fan transitions and supplies no cadence measurement. [Passive measurements](evidence/passive-fan-pwm-1s.csv) · [SGEMM trace](evidence/m40-stock-cuda-run.ndjson) · [Inference trace](evidence/m40-stock-qwen-fp16.ndjson)

### How to measure the actual pass

The firmware has fan-loop log sites immediately before the semaphore wait and before release. A timestamped, loss-checked record of the release site would identify a completed pass even when all six fan values repeat. With both markers on the same BMC clock, release-to-release intervals measure cadence, and wait-entry-to-release intervals include lock wait and processing. A marker after acquisition would separate contention; timed sensor calls or independent retry counts would be needed to isolate acquisition cost. An internal accumulator advances by the configured sleep value, so its numeric value is not elapsed wall time.

I found no such event stream in the saved captures or a verified read-only command exposing it on this installation. The OCSD update count in the native dump belongs to the option-card table. Group winner IDs, raw PWM, IPMI read timestamps and HTTP response timestamps each lack a one-to-one pass guarantee. Reading the same register faster improves the edge brackets but cannot count silent passes. [Native dump](evidence/approved-ilo-reset/fan-info.txt) · [HPE iLO 4 REST reference](https://hewlettpackard.github.io/ilo-rest-api-docs/ilo4/)

If an already-enabled diagnostic stream can supply those markers, collect several hundred consecutive passes through naturally quiet and active periods. Record sequence gaps, BMC timestamp resolution, median, 5th/95th percentiles and maximum gap per condition. Pair those intervals with host workload and retry observations. A trace that requires enabling firmware diagnostics would need separate approval, and its logging cost would need measurement. The actual cadence and its dependence on load remain unverified.

## Normal output behavior

An update means **one eligible fan on one completed native calculation**, regardless of how many clients have read its last PWM. The model accepts the stock ordinary candidate in raw 0–255 units. Only physical fans 4, 5 and 6 participate, with independent histories. On initial entry it emits the current candidate immediately.

| New stock request | Emitted command |
|---|---|
| At or above the held output | Immediately emit the request and clear pending state. Every new higher peak takes effect on this pass. |
| First decrease | Keep the current output and remember the lower request. |
| Same or lower on a confirming pass | Emit the previously requested lower level. If demand has fallen further, start confirmation for the remaining decrease. |
| Any increase over the previous ordinary request while still below held output | Keep the held output and restart confirmation at the rebounding level, including when it is below the first pending request. |
| Fault, blowout, forced or service mode, loss of eligibility, controller restart or fan replacement | Discard normal history. Give the native mode its original output and precedence. Re-enter ordinary control from fresh stock demand. |

The one-pass version confirms on the next eligible pass. The timed version confirms on the first later pass at least five monotonic seconds after the pending decrease began. It needs no additional timer interrupt, polling loop, Linux service or external controller. An isolated upward pulse still reaches the fan and can last longer on its falling edge.

For example, stock requests of `93, 86, 93` across three passes produce `93, 93, 93` with next-pass confirmation. The dip genuinely disappears. For `100, 80, 90`, the third request cancels the pending 80 and keeps the command at 100. A further 90 confirms 90 under the one-pass rule. This avoids a downward output transition on the very pass where demand rebounds.

For stable lower demand and a constant pass period T, the timed version delays the decrease by `ceil(5/T) × T` after the first lower observation. At 2.71 or 5.42 s this is 5.42 s. At 4.99 s it is 9.98 s. With varying periods the additional overshoot beyond five seconds can approach a full observed pass gap. If a single-pass delay is the overriding requirement, use the count rule. If five seconds of persistence is the requirement, use elapsed time and qualify the longest audible high plateau.

## Offline replay

The replay uses per-channel reading times, splits workload phases, seeds each phase from its first observed duty and places changes only on ticks compatible with their observed brackets. It takes the midpoint of the widest compatible phase interval for each chosen period. It assumes no unobserved reversals or publication delay and uses stock **reported output as a proxy** for eligible normal demand. No native group-demand, override-state or fan-tachometer stream accompanied these captures. The model runs once per inferred pass. Each row below applies to each of the three target fans, rounded.

| Trace and assumed period | Stock transitions | One-pass hold | Five-second hold | Mean duty increase, one-pass / timed |
|---|---:|---:|---:|---:|
| Passive, 5.42 s | 9 | 3 | 3 | 0.33 / 0.33 percentage points |
| Passive, 2.71 s | 9 | 9 | 3 | 0.17 / 0.33 pp |
| SGEMM load, 5.36 s | 7 | 5 | 5 | 0.10 / 0.10 pp |
| SGEMM load, 2.71 s | 7 | 7 | 5 | 0.05 / 0.10 pp |
| Inference, 5.42 s | 3 | 1 | 1 | 0.05 / 0.05 pp |
| Inference, 2.71 s | 3 | 3 | 1 | 0.02 / 0.05 pp |

Both variants covered the stock candidate at every reconstructed pass in these replays. The SGEMM rise to 110 counts remained available on the same pass. During the passive timed replay, each fan spent about 22 extra seconds at 93 instead of 86. Sound pressure, RPM and resulting temperatures were unmeasured. In particular, replaying the logged duty cannot predict how changed airflow would affect subsequent PCI 3 readings or the time to the M40's 75°C experimental stop. [Workload results](m40-stock-cuda-report.md)

## Firmware integration and rollback

The logical insertion point is the **ordinary per-channel output path after FASTEST arbitration and the existing ordinary demand processing, with native protective limits and exceptional outputs retaining final authority**. Keep the group winner and demand available for diagnostics. Preserve separate values for stock demand history and the command actually issued. The native downward limiter reads a saved previous output, and the firmware also records the final channel duty. Feeding a held value back as stock history could alter the next ordinary calculation. Leaving hardware-facing telemetry at the unheld value would misreport delivered duty. Any binary integration must audit both uses, all mode transitions, and skipped channels. A final native clamp or forced output must still take effect immediately in either direction. [Grouping and PWM tables](evidence/approved-ilo-reset/fan-info-g.txt) · [Saved output path](/tmp/holoshed-m40-test-z8tWw9vh/health.s:37373)

The compiled standalone candidate keeps the emitted level, previous ordinary request, pending level, flags and timestamp for each channel. Its ARM layout uses 40 bytes for three channels and the duration, plus a 12-byte proposed state during a selection. These are offline sizes. The firmware still needs a verified monotonic source, state ownership and reset invalidation. [Qualification results](hold-qualification.md)

The state machine fits in a small amount of RAM. **The unresolved question is where the firmware can apply it safely.** The recovered path interleaves control history, reporting and exceptional-mode handling. Safe storage ownership, code space, calling conventions, execution budget and complete precedence across alternate paths still need verification. Changing a threshold or holding the last register write alone would leave those issues unresolved.

At this stage rollback consists of ceasing to run the offline model. A future RAM-state reset would clear history only. It would not remove a firmware modification. Before any separately approved binary trial, retain an independently identified known-good image and qualify restoration on equivalent expendable hardware. Restore that image to remove a modification, then verify firmware identity, stock duty/winners, fan redundancy and protective configuration. Restoring HPE stock also removes the patched CLI. HPE's iLO 4 failed-flash recovery depends on a functioning recovery path; board-level recovery can be necessary. HoloShed has no demonstrated rollback for a failed custom flash. [Gen9 recovery documentation, p. 257](https://support.avaya.com/css/public/documents/101016401#page=257)

The next evidence to seek is a pass-stamped stream containing ordinary demand, final duty and exceptional-mode state. It would support shadow comparison without driving a fan. Qualification would require unchanged arbitration on identical inputs, zero additional rise delay against stock, verified native fault precedence, accurate actual-output telemetry and an acoustic benefit under matched normal activity. Sustained thermal testing would require its own approval.

## Reproduction

### Fixed fan spacing below half duty

The operator previously heard less harmonization on this chassis with roughly two percentage points between fans below 50% speed. For the offline comparison, five raw PWM counts represent 1.96 percentage points of duty. The analysis compares reported commands within each sequential sweep. Rotor RPM, simultaneous fan state and sound level were unavailable.

I compared two fixed assignments. In physical fan order 1–6, the rear-only assignment adds `0, 0, 0, 0, 5, 10` counts. The wider assignment adds `0, 0, 5, 6, 11, 16`. The latter maps the observed fans 2–6 plateau of `82, 82, 86, 86, 86` to `82, 87, 92, 97, 102`. Five-count offsets applied independently within each matched group would leave near-matches between groups. Both assignments stay fixed when demand shifts, and fan 1 follows stock.

| Passive capture, 181 sweeps | Rear trio separated by ≥5 counts | Every pair separated by ≥5 counts | Mean duty added across six fans |
|---|---:|---:|---:|
| Stock | 0 | 0 | 0 |
| Rear only | 179 | 0 | 0.98 percentage points |
| Fans 2–6 | 179 | 179 | 2.48 percentage points |

The sample-weighted comparison isolates spacing from the downward hold. It treats each archived PWM as an ordinary eligible output. In the Qwen inference phase, the wider assignment separated every pair in 150/150 sweeps. During sustained SGEMM it did so in 80/132. I chose a linear taper for the comparison, with full offset through 102 counts (40% duty) and zero at 127 counts (49.8%) and above for each channel. This gives up spacing as demand rises. The stock request remains covered throughout. The 40% taper start is a modeling choice. All exceptional outputs must retain native precedence, independently of the reported duty.

The wider assignment raises fan 6 by up to 16 counts, or 6.27 duty points. The rear-only assignment costs less and leaves fans 2 and 3 matched. An acoustic comparison should use stock, hold only, hold plus rear spacing, and hold plus wider spacing at matched low-load conditions and a fixed listening position. Compare pulsing on steady plateaus separately from transitions. If rear spacing resolves the audible effect, the extra duty of wider spacing buys little. The open firmware questions about protective modes, actual-duty reporting and recovery apply to both. Run `python3 -B offline/stagger.py` to reproduce the per-phase counts. [Spacing model](offline/stagger.py) · [Boundary and composition tests](offline/test_stagger.py)

### Hold replay and tests

Both commands run offline from the investigation directory.

```sh
python3 -B -m unittest discover -s offline -v
python3 -B offline/replay.py
```

The replay uses the Python standard library and local trace files. The full test suite also requires a C11 host compiler named `cc`. The optional stock ARM experiment uses Unicorn and the hash-verified reference ELF. The passive CSV preserves six per-fan time/value pairs per sweep. The GPU workload files are the original NDJSON. [Model](offline/fan_hold.py) · [Cadence and replay analysis](offline/replay.py) · [Tests](offline/test_fan_hold.py) · [ARM experiment](hold-qualification.md)
