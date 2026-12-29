# Engine buffer and timer handoff

The [engine grid](engine-clock.md) selects task `0x2247c000`. The next [553 events](dvc-buffer.ndjson.gz) include five more engine clock samples, the engine sleeping on timer 208, and 15 samples from a busy peer. The last poller wait selects [the ERS parent](beacon-start.md) at `0x24f5b000`.

## What the countdown measures

The fan task has already run and [retried its service lookup](worker-delays.md). Timer 407 belongs to its current wait. Its recorded deadline is 556554154411 in Q32 seconds. At the last sample the simulated clock reads 556378060752. Subtracting and multiplying by 1000 / 2³² gives **41.000 simulated ms until timer expiry**. The power manager's own timer 47 has **264.988 simulated ms** remaining. The [deadline check](../../offline/check_fan_deadline.py) follows both owners through the first 40 recordings and rejects an intervening dispatch of either task.

The [previous expiry](busy-grid.ndjson.gz) shows why the distinction matters. The kernel selected the fan task, its lookup returned 138, and the worker rearmed the same timer for 125 ms. Since then 37 USB, 27 engine and 20 further samples account for 84 ms on this grid. That leaves 125 − 84 = 41 ms. The power manager may still be asleep at the next retry. Its own wakeup does not guarantee service publication.

Expiry, task selection, successful service lookup and the first PWM command are distinct events. A peer in partition 17 looks up `HEALTH` and receives 138 during this interval. That gives no evidence about the fan task's next `pwrmgr_api` result. The emulator supplies time on a 1 ms grid, including a sample after each observed 40-million-instruction peer slice. Neither the instruction budget nor the timer differences predict real startup latency.

## Observed ARM behavior and modeled inputs

- The [buffer observer](../../offline/dvc_buffer.py) connects handle 62 from the earlier [region catalog](region-catalog.md) to the engine's view at handle 10. It checks all 16 descriptors for the 64 KiB region starting at physical `0x67fc0000`. Only the first 4 KiB receives persistent simulated backing. The three fills at local `0x6d000`, `0x6d000` and `0x6d5b4` each clear 365 words before writing 7, 6 and 3 bytes respectively. The observer checks writeback, reads and the full page. Zero and `0xa5` initial backing produced identical event metadata through the first 104 events in exploratory continuations.
- The engine makes 15 accesses on the modeled board page. Reads return synthetic zeros. Writes are checked and discarded. The halfword store at offset `0x424` carries 1460. No device completion, display output or external network activity follows from these checks.
- Three local `dlbuf` calls use handle 215. Each 2,112-byte request splits at 1,164 bytes and has a matching reply. The engine arms timer 208 across a preemption and waits for approximately half a second. This is a requested wait. The replay stops before it expires.
- Partition 43 then exchanges 588 and 12 bytes, followed by 16,456 and 1,880 bytes, with partition 19. Counts describe copied bytes. A short response does not establish that a full receive buffer was populated. Two filesystem sequences use operations 8, 12 and 9. The client waits on timer 97 before the busy peer runs.

## Reproduction

Run `python3 -B offline/check_dvc_buffer.py` for the [metadata checks](../../offline/check_dvc_buffer.py) and 13 negative controls. Run `python3 -B offline/check_fan_deadline.py` for timing. Use the [cold runner](health-retry-clock.md) with `--through-dvc-buffer` to execute the [observer changes](dvc-buffer.diff) against a temporary copy of the Python harness. A fresh replay from startup matched all 550 preceding grid events and these 553 events. Saved events omit payloads. The first PWM dispatch remains unobserved in continuous startup.
