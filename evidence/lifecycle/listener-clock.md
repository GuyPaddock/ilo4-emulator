# Runnable listener and clock delivery

**The original stop came from the emulator's 256-call limit.** A longer frozen-clock run reaches the same filesystem request as a run with clock interrupts. A successful yield can return to the caller when there is no other eligible task. Treating every yield as a switch, or counting yields as elapsed time, would give a different schedule.

## Controlled comparison

All three runs continue from the same [console worker delivery](console-workers.md) at counter 69458578. The [observer](listener-clock.diff) retains the running kernel, application pages, task objects and outstanding requests. The recordings omit message payloads, paths and their hashes.

| Schedule | Recorded events | What happened |
| --- | ---: | --- |
| [Frozen, 256-call limit](listener-frozen.ndjson.gz) | 2,049 | The listener returned from 213 yields, 42 calls to operation 69 on handle 6 and one other call. The harness stopped at its service budget. |
| [Frozen, 512-call limit](listener-budget.ndjson.gz) | 2,191 | Only the [listener budget and output label](listener-budget.diff) differ from the frozen control. All 2,048 events before the limit marker match. The listener returned from 305 calls including 254 yields, then switched to PJFS. |
| [Modeled clock, 256-call limit](listener-clock.ndjson.gz) | 2,223 | The first 1,810 events match the frozen control. Four clock deliveries permit four intervening selections of partition 6 task `0x2264b000`. The listener subsequently reaches the same PJFS request. |

The clock branch admits an interrupt at service-loop index 18 on a yield by task `0x25748000` after recent successful operations 69 and 90. This is a deterministic exploration choice. The harness checks the current task, timer and task objects, saves the supervisor context, uses the existing modeled callback frame outside the active application prefix and restores the context. It checks the application prefix, registers and queued kernel work before continuing. The existing counter search invokes the stock callback at the first modeled tick satisfying the next deadline. Stock code chooses the next task.

The trigger index does not come from hardware. In separate exploratory runs from the saved console state, changing only the index to 24 or 30 still produced four deliveries. Index 19 produced fourteen. All reached the [same later task selection](listener-workers.md). Only index 18 is the archived clock baseline. The sensitivity runs do not establish hardware timing or a requirement for timer interrupts to finish this loop.

## Other native activity

- Three clients in partitions 44, 42 and 40 each block three times on partition 19. In each round the first request pairs directly. The next two enter the same pending tree at depths one and two. The observer follows the request records through receive and reply. It compares page contents and stores for 16,456-byte requests and 1,880-byte replies. Two additional exchanges come from the listener.
- One registration uses a direct region handle. The other uses handle 257 referring to view ID `0x8f54`. The existing region checks verify the actual view and its source. A monitor receives a task reference in newly populated slot 411. The event worker acquires endpoint 412 in the same namespace. The replay checks the existing leaf, unused slot, updated counts and object links on both allocations.
- The event descriptor crosses a page after 40 of 48 bytes. The observer translates both pages and compares the resulting images. The reply crosses the same boundary after eight of 16 bytes. The kernel uses different scratch registers here, so the observer follows the receive record and paired client through completion. The reply value is 22. Delivery alone does not establish application success.
- Three local NetworkService exchanges complete. No external network is attached. The endpoint at the end of the trace is a 72-byte PJFS header at descriptor `0x541ecc`, command 12 with 2,048 bytes of reply capacity. The reply remains outstanding.

The four modeled ticks advance Q32 time to 555905700248, leaving 25.979 simulated ms until the fan retry and 374.968 ms until the power task's timer. The [deadline checker](../../offline/check_fan_deadline.py) includes the timed branch once and excludes both alternative traces. It does not predict a successful lookup, physical time or initial PWM dispatch.

## Reproduction

Use the [cold runner](health-retry-clock.md) with `--through-listener-frozen`, `--through-listener-budget` or `--through-listener-clock`. Run `python3 -B offline/check_listener_clock.py` for the [archived comparison](../../offline/check_listener_clock.py) and 27 negative controls.
