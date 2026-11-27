# HoloShed — Long-Term iLO 4 Firmware Emulation Mission

## Mission

Develop a reproducible, increasingly faithful offline emulation environment for HPE iLO 4 v2.77, targeting the hardware and operating conditions of HoloShed's ProLiant DL380 Gen9.

The long-term objective is to execute authentic iLO firmware—including boot initialization, kernel services, HEALTH application startup, task creation, scheduling, thermal management, fault handling, and relevant management services—inside a simulated environment.

The emulator should ultimately support realistic, repeatable comparisons between stock firmware and experimental firmware changes, particularly the existing five-second downward-only fan-stabilization implementation.

**Work autonomously toward this objective. Do not stop at every intermediate milestone to request another instruction.**

Investigate new dependencies, implement reasonable solutions, run tests, document findings, and continue to the next logical step unless blocked by a genuine safety boundary, an unavailable essential dependency, or a decision that materially changes the project's scope.

## 1. Existing project foundations

The repository already contains substantial offline analysis and emulation work.

These include:

- A digest-verified stock iLO 4 v2.77 firmware reference.
- Extracted application, kernel, partition, and boot metadata.
- Unicorn-based ARM execution harnesses.
- Recovered INTEGRITY kernel-service behavior.
- HEALTH runtime initialization and task-construction experiments.
- A persistent fan worker capable of repeated native PWM dispatch.
- Simulated health scanning, reporting, fault events, synchronization and timers.
- Archived HoloShed temperatures, PWM measurements, and configuration diagnostics.
- A separately tested native ARM five-second fan-hold candidate.
- Firmware-integrity and recovery qualification research.

Treat the existing repository, implementation reports, test fixtures, and reproducible evidence as authoritative for current technical details.

Do not assume that the values, addresses, instruction counts, or implementation arrangements described in this mission are permanently fixed.

Preserve existing verified behavior and build upon it rather than restarting investigations already completed.

## 2. Primary objective: authentic firmware execution

Progressively execute more of the original firmware through its authentic control flow.

Prioritize:

1. Boot-metadata-driven application initialization.
2. Correct kernel object and service contracts.
3. Runtime initialization and resource allocation.
4. Native task creation and context preparation.
5. Task scheduling, synchronization, and lifecycle management.
6. Persistent HEALTH application execution.
7. Native sensor acquisition, thermal arbitration, and PWM dispatch.
8. Fault detection, protective cooling, recovery, and reporting.
9. Broader boot, management, and hardware behavior as necessary for emulator fidelity.

The ultimate goal is to let firmware execute its own startup and operational logic instead of having the test harness manually select application routines.

Start from the highest authentic entry point currently supported. Extend backward toward earlier boot stages and forward toward runtime behavior as evidence and dependencies permit.

Do not require a complete physical boot-ROM emulator before making useful application-level progress.

## 3. Kernel and operating-system emulation

Develop a persistent kernel-object model for the firmware's relevant operating-system services.

This should include, where necessary:

- Tasks, contexts, handles, priorities, and parent-child relationships.
- Semaphores, synchronization ownership, waits, and releases.
- Timers, clocks, sleep operations, timeouts, and scheduling.
- Region objects, memory mappings, permissions, and ownership.
- Interprocess communication and service requests.
- Interrupts, exceptions, and task termination.
- Device and peripheral access.

Whenever possible, identify a service's behavior by inspecting and executing its authentic kernel handler.

Distinguish the kernel operation's implementation from admission checks, context switching, bookkeeping, and other surrounding behavior.

Use deterministic modeled services where full kernel execution is not yet feasible.

Do not invent successful returns or side effects and present them as verified.

Experimental assumptions may be used to discover downstream behavior, but must be recorded and excluded from claims of authentic execution.

## 4. HoloShed hardware simulation

Build a virtual representation of the relevant DL380 Gen9 environment.

Model hardware and firmware-visible conditions including:

- Temperature sensors and thermal-zone inputs.
- Fan PWM registers and tachometer feedback.
- PCIe device and cooling demands.
- CPU and memory thermal conditions.
- Fan presence, failure, and recovery.
- Platform identification and hardware configuration.
- Power, reset, and relevant management events.

Prefer actual archived HoloShed observations over invented values.

Distinguish captured observations, inferred parameters, and synthetic test inputs.

Support deterministic reproduction of recorded operating conditions and controlled injection of exceptional events.

Do not require all hardware to be modeled before exercising the portions of firmware that can already run.

## 5. Native scheduling and timing

Progress beyond externally scripted fan passes toward firmware-driven execution timing.

Recover and model task priorities, time slices, timer operations, waits, interrupts, wakeups, and synchronization.

Aim for a system in which the firmware determines when sensor scans, fan-control passes, and reports execute.

Measure simulated execution timing and scheduling behavior separately from physical hardware timing.

Do not infer real-time latency, acoustic benefit, or hardware response from a model whose timing remains externally imposed.

Use recorded HoloShed timing observations to validate the scheduler and identify discrepancies.

## 6. Execution tracing and observability

Provide reproducible tracing of relevant firmware activity.

Support:

- Instruction and basic-block execution.
- Branches and indirect calls.
- Task creation, termination, and context switching.
- Kernel-service requests and returns.
- Synchronization acquisition and release.
- Memory accesses and mapping faults.
- Stack usage and integrity.
- Sensor input, thermal arbitration, and fan-register output.
- Protective reactions and recovery events.

Prefer configurable tracing so routine tests remain efficient while deeper investigations can capture detailed execution history.

Make it possible to distinguish firmware-generated actions from emulator-supplied behavior.

Trace coverage must not be interpreted as proof that unexecuted firmware is unnecessary.

## 7. Fidelity and validation

Treat emulator correctness as an engineering objective requiring independent evidence.

Validate the stock emulator before using it to qualify experimental firmware.

Compare stock behavior against archived HoloShed observations, including PWM commands, sensor readings, fault reactions, reporting, and relevant timing.

Track mismatches rather than hiding them behind hard-coded expected results.

Expand the model where discrepancies reveal important missing inputs or incorrect service behavior.

Use synthetic scenarios to exercise conditions absent from normal captures.

Maintain three distinct evidence categories:

**Verified:** Behavior established by authentic firmware execution, supported metadata, or independent reference evidence.

**Modeled:** Behavior supplied by an explicit emulator implementation with documented assumptions.

**Exploratory:** Behavior produced using provisional assumptions to investigate later execution stages.

Never promote exploratory observations into verified conclusions without additional evidence.

## 8. Fan-hold integration and experimental firmware

Preserve the existing five-second downward-only fan-hold implementation and its offline qualification suite.

The intended behavior remains:

- Stabilize brief, small downward requests for rear fans 4–6.
- Preserve prompt increases in demanded cooling.
- Respect native thermal protection and authoritative control.
- Avoid persistent stale state after failed writes, exceptional selections, resets, and mode changes.
- Preserve native thermal management without depending on a host-side daemon.

The fan-hold implementation remains a separate development track until a defensible integration method is established.

Use the emulator to improve understanding of the original worker's execution, timing, memory ownership, synchronization, and lifecycle.

When an authorized integration mechanism becomes available, support differential execution of stock and modified firmware under equivalent simulated conditions.

Do not assume that emulator success establishes physical fan behavior, update compatibility, or recoverability.

Do not sacrifice emulator correctness to accommodate the experimental hold.

## 9. Firmware-image and loader research

As emulator fidelity improves, investigate the authentic application loader, memory-region creation, boot metadata, and execution permissions.

A longer-term capability should be to verify whether proposed changes preserve the original application's mappings, execution paths, and runtime behavior.

Prefer executing the real loader and kernel instructions over manually creating the desired mappings.

Maintain the existing firmware-integrity requirements.

Preserve unrelated boot, kernel, recovery, update, and SPI functionality.

Do not interpret unused address space, unexecuted instructions, or padding as permission to repurpose them.

A flashable firmware image is not required for completing the emulator milestones.

## 10. Development workflow and autonomy

Operate as a continuing engineering project.

At the beginning of each work session:

1. Review the long-term mission and current progress.
2. Identify the highest-value unresolved dependency.
3. Select a bounded implementation or investigation that advances the long-term objective.
4. Carry out the work.
5. Add or update reproducible tests.
6. Record evidence, limitations, and results.
7. Continue to the next useful task when practical.

Do not stop merely because one kernel operation, memory mapping, or hardware service is unknown.

Investigate it, recover its contract, implement a supported model, and continue.

When one path is genuinely blocked, move to an independent task that advances emulator fidelity.

Avoid repeating completed investigations or conducting open-ended reverse engineering without a concrete engineering question.

Prioritize meaningful working software over accumulating reports.

## 11. Project documentation

Maintain concise, living project documentation.

At minimum, track:

- The overarching mission.
- Current emulator capabilities.
- Verified and modeled kernel services.
- Supported firmware startup stages.
- Task-lifecycle and scheduling coverage.
- Hardware models and input sources.
- Regression and differential test results.
- Known fidelity limitations.
- Current blockers and next engineering priorities.

Keep detailed traces and evidence in separate files rather than expanding progress reports indefinitely.

Update the status documentation after meaningful implementation changes.

Use Git commits to preserve reproducible milestones.

At the end of a substantial work session, summarize what changed, what was verified, what remains modeled, and what the next autonomous priority is.

Do not treat that summary as a request for new instructions.

## 12. Safety and deployment boundaries

All development and testing must remain offline unless explicitly authorized otherwise.

Do not flash HoloShed, modify running iLO memory, alter live fan settings, bypass firmware authentication, or perform disruptive hardware tests.

Read-only acquisition of additional hardware data requires separate authorization when it involves accessing the live server.

Do not modify firmware boot, recovery, authentication, or update mechanisms as a shortcut to emulator progress.

Do not claim successful boot, safe deployment, or physical recovery solely from simulated execution.

If a cybersecurity restriction or other mandatory safety boundary prevents an operation, respect it. Preserve completed work and proceed with independent permitted tasks.

## 13. Definition of long-term success

The project succeeds when the emulator can:

1. Initialize authentic iLO firmware using its own boot and application metadata.
2. Execute the relevant original kernel and HEALTH code through a consistent simulated runtime.
3. Create, schedule, and manage firmware tasks through their normal lifecycle.
4. Produce thermal and fan-control behavior that substantially agrees with independent HoloShed observations.
5. Exercise realistic fault, recovery, and concurrency scenarios reproducibly.
6. Provide detailed traces suitable for identifying correctness and integration problems.
7. Compare stock and experimental firmware implementations under equivalent conditions.
8. Clearly identify which remaining results require physical hardware validation.

Full physical-controller emulation is an aspirational extension, not an absolute prerequisite for useful progress.

The emulator should remain valuable even if rebuilding or flashing a modified firmware image never becomes possible.

---

## Standing instruction

**Continue developing the most faithful practical offline iLO 4 emulation environment possible.**

Use authentic firmware execution wherever feasible, document every modeled dependency, validate against real evidence, and make steady progress toward continuous boot-to-runtime execution.

Work autonomously through intermediate milestones. Seek additional direction only when required by an actual authorization boundary, an essential unavailable dependency, or a material engineering decision that cannot reasonably be resolved from the project's existing goals.

Do not repeatedly stop for approval of routine implementation and investigation steps.

The objective is a working, reproducible engineering environment—not an endless sequence of isolated investigations.