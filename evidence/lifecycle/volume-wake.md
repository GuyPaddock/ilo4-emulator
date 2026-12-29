# What HEALTH did with the released platform table

The [previous checkpoint](volume-events.md) stopped with event 128 queued. The [next replay](volume-wake.diff) follows the stock scheduler through receipt, logging, registration and three internal NetworkService waits. This is the populated startup path. No worker fixture is inserted.

## Observed schedule

| Modeled board counter in µs | Event |
| --- | --- |
| 33,777,042 | HEALTH is blocked on the 40-byte notification. The bound iLOEvents worker owns a separate wait on timer 167 with 429,496 Q32 units remaining. |
| 33,777,043 | The kernel first selects the polling task in partition 6. |
| 33,777,142 | The event worker resumes its saved frame with status zero. Its clock is one Q32 unit past the deadline. Operation 59 transfers the queued type-4, code-128 message. HEALTH returns through 0x7e470 with R0 zero and the original stack pointer. |
| 33,780,242 | After 30 BLACKBOX exchanges, HEALTH has registered SAWBASE, resolved the semaphore and bound MR81000. It arms timer 66 for its first 125 ms NetworkService wait. |
| 33,905,243 and 34,030,244 | The kernel wakes HEALTH twice. Both lookups return 138 again and the third wait starts. |

The last two wakes are 4,295 and 4,294 Q32 units past their respective deadlines, about one simulated microsecond. The observer checks the requested interval separately from the time at which the kernel selects the task. These are local service-directory lookups. They demonstrate neither network connectivity nor a physical fan period.

## Evidence of table use

The native sender calls handle 79. The kernel copies 4,164 bytes into the logger for each record. The [observer](../../offline/volume_wake.py) compares the transferred bytes after the 68-byte header with the physical table. It checks the record class, length and class-relative index. The observed tags are the table types plus ten. This interpretation is specific to these messages.

| Record type | Matches | Bytes per record |
| --- | ---: | ---: |
| 1 | 1 | 96 |
| 3 | 7 | 128 |
| 10 | 22 | 208 |

The first nested iLOEvents send from the logger queues. The other 29 pair with a waiting receive. Each exchange returns four bytes to HEALTH. The reply observer follows the sender's local address and original physical page through dispatch. The recorded prefix is 0x06000000 and the backing page is 0x22928000. A fixed virtual prefix from a different schedule would misidentify that page. The recording retains structural fields without the message bodies.

At the queued handoff, each network wake and the final wait, all three reload locks are released. The four-page digest matches lock release. The count remains seven, with register fields 16 through 21 and zero. Logging the seventh entry establishes one use for it. These samples cannot exclude intervening writes or establish the fan worker's interpretation.

## Limits and next dependency

The [sparse platform data](fan-volume.md) still uses synthetic envelopes around six captured register primitives. The separate seventh entry is synthetic. The CQSBKT transport still returns modeled status 12. This run does not establish another physical fan, a valid control policy or a PWM write. The [next populated run](volume-retries.md) compares peer activity with the [empty schedule](health-peer-queue.md). Follow the populated table through service publication and the actual fan worker's count, mode and output decisions.

## Reproduce

The [checker](../../offline/check_volume_wake.py) validates the preceding occupied schedule, the [new suffix](volume-wake.ndjson.gz) and ten deliberately altered observations. A cold run also compares the original prefix digest and all 1,637 plus 163,083 preceding rows. The post-publication archive requires the stock input and the pinned Unicorn environment for the cold run.

```sh
python3 -B offline/check_volume_wake.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-wake
```
