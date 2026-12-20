# HEALTH receives both SNTP replies

The [paired naming replay](stack-naming.md) ends when HEALTH first asks for `SNTPService`. The exploratory branch now continues until the directory answers HEALTH’s next lookup for `smif_service`. The unassisted branch still reaches NetworkService wait 69. The fan constructor and first PWM write remain downstream.

## Observed stock execution under modeled inputs

| Stage | Evidence |
| --- | --- |
| Resume | Partition 31 (`sntp.elf`) resumes at the saved return point after its 860-byte NetworkService reply. It issues PJFS commands 8, 8, 13, 4 and 9 for each of `i:/vol0/cfg/sntpsdn0.bin`, `sntpsdn1.bin` and `tz.bin`. The payload lengths are 272, 272 and 144 bytes. |
| Create | At local PC `0x11724` the parent calls `0x17a5c90` with priority 127, entry `0x115c0`, argument zero, 8 KiB of stack, name `VascomSNTP` and handle output `0x42bd8`. The call returns zero. Operation 54 activates handle 68. A separate task named `sntp` starts at `0x109f8`. |
| Publish | VascomSNTP calls `0x1881164` with name `SNTPService`, handler `0x11288` and lengths 280 and 548. Its queue uses source 72, mutex 74 and ready handle 75. Name removal returns 138. Publication succeeds during HEALTH’s third wait. |
| Retry | HEALTH reads three results of 138 at descriptor offset 20. PC `0x18818bc` compares the status with retry counts 0, 1 and 2. Timer 66 runs for 2²⁹ Q32 units (125 ms) each time. HEALTH resumes at `0x1881864`. The fourth lookup succeeds with handle 98. |
| Transfer | Eleven clients obtain bindings to the same endpoint. By the stop, 17 requests reached the worker, 16 replies completed, one request was in progress and five remained queued. HEALTH sent 8 bytes and received 548, then sent 148 and received 148. Both calls resumed with result zero. |
| Next dependency | HEALTH calls the directory on handle 5. The directory returns 138 for `smif_service`. Stop before the caller reads that value. Trace its branch and the provider next. Earlier 138 results resolved during startup, so this one alone cannot establish a permanent dependency failure. |

The three timer expiries occur at modeled counts 42,577,042, 42,702,042 and 42,827,042. The timers account for 375 ms of simulated waiting. This gives no measurement of physical boot speed or fan cadence.

## Next provider candidate

Partition 11 (`chif.elf`) maps `smif_service`, `smif_service_TASK` and `smif_service_dispatch` at local addresses `0x180dc`, `0x18598` and `0x2a4a4`. At the stop its initial task has received the 548-byte SNTP reply and queued a second call on handle 74. That call is still waiting for delivery. Partitions 7, 22 and 34 each saw three directory results of 138 for `smif_service` during this continuation. Follow partition 11 after its second call. The labels identify a candidate. Actual service registration remains unobserved.

## Model and checks

The [emulator changes](sntp-start.diff) apply to temporary Python sources. The run retains the [platform and storage assumptions](health-reload.md) and the earlier two modeled iLOService transports. The model supplies volatile filesystem behavior and synthetic zero reads for partitions 29 and 20 at `0xc00000a0` and partition 19 at `0xd1000000`. The existing clock supplies STACKVAS samples. Longer instruction budgets allow two peers to reach their next trap. Two partition 29 calls with handle zero reach the kernel, which returns 16 for operations 153 and 88. A task named `brownout` queues a GPIO request at priority 190 alongside priorities 1 and 127. Its name alone does not establish a power failure.

[Instruction observers](../../offline/sntp_start.py) translate HEALTH’s service name at local `0x8a58c` under the current dispatch prefix. [Transfer checks](../../offline/sntp_message.py) compare both mapped pages, request pairing, descriptor cursors and payload bytes for the observed SNTPService and LogService calls. The kernel performs the transfers. The trace also checks 26 STACKVAS callbacks and returns, 56 clock word reads, and a receive spanning a task switch. The emulator supplies no SNTP lookup result, SNTP reply, live network access or wall clock synchronization. No IP lease, physical configuration contents or fan behavior can be inferred.

## Reproduce

Use the [stock input and Linux prerequisites](health-retry-clock.md). The first command needs only Python and the archived traces. The second rebuilds the temporary harness, runs the focused tests and compares both branches and the continuation.

```sh
python3 -B offline/check_sntp_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-sntp-start
```

The [checker](../../offline/check_sntp_trace.py) verifies the handoff from the earlier trace, all [4,805 continuation events](sntp-start.ndjson.gz) and 18 deliberately changed records. [Isolated tests](../../offline/check_sntp_start.py) exercise both constructor selectors, service entry, lookup branches, stale address translations and synthetic descriptor transfers. The trace is reproducible evidence for this exploratory configuration. Its agreement with the model cannot independently validate the modeled inputs.
