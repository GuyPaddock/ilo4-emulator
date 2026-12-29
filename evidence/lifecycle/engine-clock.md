# Clock delivery during engine service calls

The [previous return](engine-service.md) leaves partition 1 running with local handle 213. The new [grid recording](engine-grid.ndjson.gz) follows **97 native switches and 27 clock callbacks** to the next selection of the engine. Timer 407 has **61.000 simulated ms** remaining. The power manager has **284.988 simulated ms** left on timer 47. No fan or power-manager execution occurred here. Neither deadline predicts when the first PWM command will occur.

## Scheduling experiment

The [emulator extension](engine-clock.diff) samples the modeled clock when the selected engine resumes at `0x1780a28`. It verifies the preceding selection and the still-blocked fan's timer record. It preserves the earlier USB schedule. The stock callback queues work and the stock kernel chooses the next task at a supervisor call. The emulator does not pick the poller or advance the clock at a restarted instruction.

| Continuation | Events | Elapsed simulated time | Last observation |
| --- | ---: | ---: | --- |
| [Frozen](engine-frozen.ndjson.gz) | 7 | 0 | First local request copied, receiver selected |
| [500 µs steps](engine-half.ndjson.gz) | 545 | 13.5 ms | Poller waits after the second USB reply, engine selected |
| [1 ms steps](engine-grid.ndjson.gz) | 550 | 27 ms | Same boundary, one additional switch |

The two timed runs each yield 27 poller samples at indices 87,233 through 87,259. Each time the poller arms timer 55 for 4,294 Q32 units, just under one microsecond. The clock model coalesces these short waits. The intervals describe sample placement in this experiment. They do not measure hardware preemption latency or instruction throughput.

Both timed schedules observe task `0x24635000` wait on handle 95 at 10 simulated ms, after 20 and 10 samples respectively. Only the 1 ms schedule reaches a wait by partition 39 at 15 ms. That task's handle 47 belongs to a different namespace from the power manager's timer. Only the 1 ms branch contributes to the [timer chronology](../../offline/check_fan_deadline.py).

## Restart versus completion

With a frozen clock, operation 91 on handle 160 finishes directly. On both timed schedules the first sample queues work, the kernel moves the saved PC back four bytes to `0x1780a6c` and R3 advances by six. The engine runs again after the poller waits. Its result, subsequent lookup and transfer metadata agree with the uninterrupted run. The switch reports 16 pages mapped during this turn compared with 20 on the uninterrupted path. That count belongs to the per-turn emulator mapping table. This comparison does not establish full memory equivalence.

All six restarts in each timed trace lead to successful operation 91 returns with the saved R3. Seven other switches occur after operations on semaphore 212. The kernel records success and leaves the engine runnable at the return PC. The observer checks depth and ownership before the call and after the switch. Four releases clear the owner and three acquisitions restore depth one with the engine as owner. Treating every semaphore call that switches tasks as blocked would reject these legitimate transitions.

## Local exchanges and remaining boundary

The engine completes four partition 19 exchanges, eight 40-byte event deliveries, three filesystem sequences and two USB exchanges. The event sender and receiver have distinct namespaces and prefixes. The kernel has selected the receiver before the first descriptor read. The observer checks the binding, paired records, both descriptor cursors and backing pages. Each USB request transfers 460 bytes in 115 word stores. Each reply transfers 3,084 bytes in 771 word stores. Saved traces exclude message contents, paths and payload hashes.

The engine reads the same synthetic board word at `0x80200070` as the earlier USB observer. The clear bit-24 sample and existing filesystem and busy-device models remain assumptions. The final switch selects the engine at counter 69,548,562 in the grid run. A separate exploratory continuation encountered a store at local `0x6d000` mapped to the start of [MRDVCBUF](region-catalog.md). The recording ends before that store. The [buffer continuation](dvc-buffer.md) checks the backing and observes the first three fills.

Run `python3 -B offline/check_engine_clock.py` for all three [trace checks](../../offline/check_engine_clock.py) and 28 negative controls. The [cold runner](health-retry-clock.md) accepts `--through-engine-frozen`, `--through-engine-half` and `--through-engine-grid`. A fresh stock cold replay matched all 550 grid events and the prior 122 engine events. The frozen and half-step controls were collected from independent continuations of the same in-memory cold-start checkpoint.
