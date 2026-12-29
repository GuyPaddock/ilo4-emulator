# Populated HEALTH reload through the event service

**Milestone.** Cold startup now follows [the first two index builds](fan-volume.md) through service discovery, a third build and release of all three reload locks. The kernel copies events 127 and 126. The run ends when HEALTH queues 128 and the kernel selects Idle. There is no scheduled PWM write on this path yet.

## What ran

The [replay extension](volume-events.diff) applies after the event-return observer on a disposable emulator tree. It selects the populated input from the beginning of reload. It compares the cold prefix digest and all 1,637 events of the original populated recording before comparing the 163,083 events in the [continuation](volume-events.ndjson.gz). The [empty run](health-event-return.md) remains a separate control.

| Modeled board counter in µs | Observation |
| --- | --- |
| 8,777,042 | Timer 66 first blocks HEALTH. The native caller already requested event 127. |
| 13,777,042 through 28,777,042 | Four five-second expirations. HEALTH resumes the saved frame, misses iLOEvents again with status 138 and rearms. |
| 32,927,837 | The provider has a paired request from its local feeder. HEALTH is still asleep. |
| 33,777,042 | The fifth expiration makes HEALTH runnable. Its lookup succeeds and returns handle 90. |

The five wake checks compare the original 1,008 record bytes, first entry, six-channel count, eight offsets and lock ownership in physical memory. The kernel and peer tasks execute between wakes. These times describe the modeled timer schedule. They say nothing about PWM cadence or a hold duration.

The changed schedule also separates a GPIO request pairing from its copy. Task 0x22601000 submits on handle 135. The kernel selects 0x22613000 before transferring the first task's 12 bytes to 0x23240000 during the second task's call. The observer verifies both request links, the cursor, the 32-byte advance and worker selection. It also checks the earlier filesystem and alert-mail queues, ROM service registration, the partition 26 supervisor restarts and a provider reference transfer. The new checks follow the observed schedule and do not supply service results.

## Event and table evidence

| HEALTH request | Measured boundary |
| --- | --- |
| Type 4, code 127 | Operation 152 transfers 40 bytes directly. HEALTH returns zero to 0x64a28 and reaches 0x69658 with platform result zero and all locks still owned. |
| Type 2, code 126 | After lock release, the send queues. The provider copies 40 bytes on operation 59. HEALTH returns zero at 0x699d0. |
| Type 4, code 128 | The next send queues on the same handle. The observer checks the actual descriptor, payload, task and queue links. No receive or return is claimed. |

The observer compares the complete four-page table against physical backing at the third builder return and at lock release. HEALTH extends the offset array with 22 type-10 entries. At 0x69728 the halfword at table offset 0x1f50 is six. The later stores at 0x9cdfc and 0x9f318 write zero and seven. At 0x699c8 the locks are free and the descriptor reads seven. The first six type-3 records still contain the captured register primitives for 16 through 21. The seventh is the pre-existing synthetic separate record with a zeroed primitive. There is no evidence of a seventh physical fan. Whether the worker consumes seven, normalizes the count again or takes a different path remains open.

The [input model](fan-volume.md#storage-and-mapping-evidence) supplies the record envelopes and sparse storage replies. The hostService CQSBKT transport still fails with modeled status 12. Neither the additional table entries nor the descriptor changes were supplied by the observer. This run alone cannot isolate the effect of that failure from the incomplete platform data.

## Next dependency

Follow the provider's timer 167, observed with 429,496 Q32 units remaining (about 100 µs), and the queued 128 request. Check the actual receive, HEALTH return and subsequent writes to the count and offsets. Follow this populated branch to fan creation and dispatch. The [empty-storage fan task](engine-resume-trial.md) and [staged worker](../../health-lifecycle.md) give comparison points only.

## Reproduce

From the repository or a clean post-publication bundle, use the pinned stock firmware and Unicorn environment. The first two checks also work independently with standard Python and the saved traces.

```sh
python3 -B offline/check_fan_volume.py
python3 -B offline/check_volume_events.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-events
```

The [continuation checker](../../offline/check_volume_events.py) also rejects seven mutations covering GPIO preemption, saved frame, count, message, register assignment, release descriptor and queued payload. Use the original `--through-fan-volume` run to compare all three earlier reload controls.
