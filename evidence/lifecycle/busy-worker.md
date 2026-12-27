# A runnable peer, timer delivery and the next fan retry

**On the one-millisecond grid the fan worker runs again.** The lookup of `pwrmgr_api` returns 138. The worker posts a new 125 ms delay and waits on timer 407. There is no PWM dispatch. The [previous recording](listener-peer.md) ended with the scheduler selecting a runnable peer after three local exchanges.

## Controlled comparison

All three schedules begin at counter 69,458,582. The priority-10 peer completes fourteen supervisor calls. Its next 40-million-instruction slice ends at `0x19d93b0`. The [emulator](../../offline/busy_worker.py) continues from that PC for at most one more slice. In every run stock instructions reach operation 69 on handle 6 at the same return PC. The elapsed hardware time for that work is unknown.

| Schedule | Events | Observed result |
| --- | ---: | --- |
| [Frozen](busy-frozen.ndjson.gz) | 18 | No clock callback. Operation 69 returns zero to the same peer. |
| [Earliest callback](busy-tick.ndjson.gz) | 23 | One simulated microsecond queues work. The next kernel call switches to partition 6. That worker samples the modeled busy peripheral, rearms timer 55 and blocks. The scheduler selects the peer again. |
| [Coalesced callbacks](busy-grid.ndjson.gz) | 840 | The kernel schedules 111 turns, including five long peer slices and 21 USB resumptions at which the model delivers a clock callback. The fan runs twice in the final interval. |

These are alternative continuations. Only the last is included in the [fan deadline calculation](../../offline/check_fan_deadline.py). The short controls end before the fan deadline and cannot establish how the fan would behave under those schedules.

## Where time enters the model

The [replay extension](busy-worker.diff) uses two bounded observation points. One occurs while the peer is running, at the instruction limit. The other occurs when the USB parent resumes from a local logging reply at `0x1780a28`. The checker ties each USB sample to the preceding reply. The clock counter and interrupt entry are modeled. The stock timer callback queues work. The next real supervisor call enters the kernel and the scheduler selects the poller. There is no synthesized yield or forced fan selection.

The poller requests 4,294 Q32 units, just under one microsecond. The grid model intentionally coalesces these short waits. It uses the previous busy-peripheral grid of 1,000 microseconds, shortening the final step to the ceiling of the remaining fan interval in microseconds. That choice can change scheduling order and the number of polls. It does not calibrate an ARM instruction rate, establish instantaneous preemption or demonstrate hardware interrupt latency.

The helper checks the current task, active timer record, wait link, and pending work. It compares R0–R12, SP, LR, PC, CPSR and the address prefix in both emulators across the callback, plus the kernel SPSR. This comparison ends before native supervisor processing. In a separate exploratory comparison of the two shorter schedules, R1 and R2 differed on return from the kernel. The other checked user registers and prefix agreed. At the next supervisor call all 17 user registers and the prefix agreed again. No full memory equivalence is claimed.

A separate sensitivity run changed the sampling interval to 500 microseconds at the peer checkpoint and allowed additional peer instruction slices. It reached the same first USB selection after ten peer callbacks instead of five, at counter 69,463,582. This was a local comparison from the same saved state. Neither exploratory comparison is part of the three archived checks.

## USB and HEALTH ownership

The USB parent makes two local calls to partition 19. Each request transfers 16,456 bytes in 4,114 stores and each reply transfers 1,880 bytes in 470 stores. The transfer observer checks the client reference, descriptor ownership and affected pages. Two later USB instruction slices continue to native supervisor calls. The parent receives BLACKBOX handle 415 through a one-slot namespace extension. The prefetch child waits on semaphore 390.

There are 22 USB logging deliveries and 21 replies before the checkpoint. The last request is still outstanding when the fan is selected a second time. Recording a delivery as a completed reply would skip that interleaving. The trace omits payloads and payload hashes.

The previous deadline was 556,017,279,204 Q32 units. After 25 full grid steps and a final 980-microsecond step, the observed clock is 556,017,283,499. The difference is 4,295 Q32 units, approximately one microsecond. This is the result of the sampling and counter conversion. The poller blocks and the scheduler selects the fan. The resource lookup returns 138 and the USB sender later yields the CPU to the fan during the final logging request. The fan observes the result and posts timer 407 on the same record at `0x229f2840`. Its new deadline is 556,554,154,411. The power manager has 348.988 simulated ms remaining on its separate timer 47.

## Remaining boundary and reproduction

A further exploratory run continued about 33 simulated ms beyond this checkpoint. A partition 25 filesystem request from `0x24082000` reached the observer's worker-ownership check. The [earlier activation](perstat.ndjson.gz) identifies child handle 303. The next step is to verify the parent, task record, request and receiver before accepting that handoff. No later fan selection is established by the archived trace.

Run `python3 -B offline/check_busy_worker.py` to check all three saved schedules and 29 negative controls. See the [cold replay commands](health-retry-clock.md) for `--through-busy-frozen`, `--through-busy-tick` and `--through-busy-grid`. Each starts independently from the stock reference.
