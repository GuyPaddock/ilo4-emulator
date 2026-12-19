# STACKVAS takes its five-second startup branch

The [previous cold trace](health-split-retries.md) ended at HEALTH's 23rd unsuccessful wait for the internal `NetworkService` endpoint. The checked [continuation](health-stack-poll.ndjson.gz) adds 5,193 records. It stops after STACKVAS requests five seconds on its own timer. HEALTH has independently armed wait 27 on timer 66 for 125 ms.

## Native scheduling evidence

STACKVAS had already slept twice for one simulated second on handle 45. The parent subsequently resumes and calls the routine at partition-local `0x16bbc`. At `0x13cc0` its return register is 1. The caller decrements the remaining count, saves 1 in R5 and takes the positive-result branch. At `0x13cf0`, R0 is 5. The trace then records a successful timer operation 70, a switch at operation 153 in state 21 and exactly `5 << 32` Q32 seconds remaining on handle 45.

The [isolated ARM controls](../../offline/check_provider_logs.py) start at the return site with synthetic inputs. They test the following decisions in stock instructions.

| Result | Remaining attempts before decrement | Next action |
| --- | --- | --- |
| Zero | Two | Call the sleep routine with 1 |
| Zero | One | Continue at `0x13fc0` |
| One | One or two | Call the sleep routine with 5 |
| Minus one | Two | Continue at `0x13fc0` |

The cold replay supplies no poll return value at this decision. The meaning of 1 remains unresolved. It does not establish external connectivity, an IP lease, endpoint publication or a timeout for HEALTH. The five seconds are unrelated to fan timing. Measured physical latency cannot be inferred from the simulated clock.

## Work performed while HEALTH waits

* **Log startup.** Stock `LogMsgSvcTask` opens `iml.log` and `gel.log` in the simulated filesystem. PJFS command 8 returns first words 3 and 4. The caller sees file descriptors 5 and 6. The first command 14 for each log returns two all-ones words and error field 22 even though the kernel transfer succeeds. Both initial 18-byte reads return zero bytes. The firmware issues additional requests with 512-byte payloads. The observer checks the payloads across service dispatches. The last of 76 requests remains outstanding at the checkpoint.
* **Zero-length read.** The checker used to count an unaligned buffer as touched even when no bytes were copied. It now counts only nonempty output spans while still comparing the entire preserved page. A separate regression checks a valid empty read, an extra page mapping and an altered destination byte.
* **DVI.** Partition 1 reads the existing modeled board sample 4. It obtains `MRDVCBUF` (physical resource row 15, `0x67fc0000–0x67fcffff`) and separately looks up `dlbuf`. The request to partition 23 and the reply are each 2,112 bytes. Their destinations split after 1,164 and 320 bytes respectively. The observer verifies task identity, ownership, transfer cursors, paired and released records, page translations and complete source and destination pages. No interpretation of the payload is assumed.
* **Shared memory.** Between those two transfers, stock operation 12 clears 6 MiB at `0x609bc000` inside the region described by `MRDOWNLOAD`. This is a different range from `MRDVCBUF`. The emulator checks the caller's packet and region bounds, supplies a private, nonzero synthetic RAM range, then verifies all 6 MiB are zero on return. No flash device is mapped by this handler. This is evidence of a startup memory operation only. No firmware update, recovery behavior or Remote Console function was tested.
* **Event traffic.** Partition 13 sends an endpoint reference to `iLOEvents`. DVI uses the existing ordinary and short-event transfer paths. The replay reuses the prior descriptor checks.

The [Python changes](health-stack-poll.diff) apply to a scratch emulator tree. Run [the cold verifier](health-retry-clock.md) with `--through-health-stack-poll`, or run `python3 -B offline/check_stack_poll.py` to check archived events alone. The clock, startup storage, host failures and peripheral approximations are inherited. No original firmware bytes are distributed or edited. The [next trace](health-log-open.md) follows the remaining log startup while STACKVAS sleeps.
