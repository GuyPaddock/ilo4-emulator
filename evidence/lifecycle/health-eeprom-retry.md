# The pending I²C request returns and STACKVAS resumes

The [previous startup checkpoint](health-peer-queue.md) left HEALTH asleep on its eighth network-service wait. This continuation adds 4,522 recorded events and reaches its eleventh wait. It follows two separate dependencies of the running scheduler.

## Cache read and retry

The I²C server's send record matches the receive record originally paired with the svcsILO cache task. The other half matches the original client request. The full verifier checks these associations through ownership and back links, then the archived checker joins the task and record identities back to the [earlier paired request](health-event-delivery.ndjson.gz).

| Observation | Evidence in the stock execution |
| --- | --- |
| Before operation 66 | Client state 21, suspended on the original record |
| Kernel begins copying | Client state 0 with the completion record visible, both transfer records still paired |
| Completion | Both cursors advanced by 16, both links cleared, the 1,032-byte response and all bytes on the client page checked |
| Transport returns at `0x24d1c` | R0 is zero. The first word of the response at SP + 24 is 29. |
| Cache caller at `0x17530` | R0 is 29. The attempt counter is 3. |
| Retry at `0x1752c` | After a nominal 50 ms timer, the counter is 2. The same request records carry a new 1,116-byte submission for offset zero. |

The client becomes runnable before the kernel has finished copying. The trace shows no intervening client execution. The server descriptor and payload occupy different pages. The client descriptor, response and original request share a third page. The observer checks the request bytes following the response and preserves all unrelated bytes. The response comes from stock instructions using modeled I²C reads and discarded peripheral stores. This experiment does not assign a hardware meaning to 29, establish a physical EEPROM error or complete cache initialization.

## STACKVAS and HEALTH

The partition 2 task activates a child through handle 68. Handle 71 is a reference to a semaphore. The verifier follows the target type, reverse link, wait list, request owner and blocked state. Later the child issues operation 98 on its own task object, enters state 5 and the parent is selected. The meaning of state 5 beyond that transition remains open.

The parent submits two asynchronous requests to the emulated `InetServer` using operation 60. The descriptors at local `0x40c84` are outside this task's stack. The checks require the handle's own request record, a matching tagged link, paired server receive, mapped guest page and 80-byte cursor advance. The kernel enters the registered callback at `0x17a3f04`, executes a semaphore release and returns through operation 168 to the saved PC and SP. Both subsequent semaphore acquisitions succeed. The scheduler stops at the next synchronous transfer after the second callback. This verifies the observed control flow and object relationships. It does not establish packet delivery or external connectivity.

HEALTH completes waits 8, 9 and 10, each time seeing lookup result 138 and starting the next 125 ms timer. It remains asleep with the eleventh deadline pending. STACKVAS has not yet published `NetworkService` in this trace. No fan-task creation or PWM output has been verified from this startup.

## Reproduction and limits

Use the [cold verifier](health-retry-clock.md) with `--through-health-eeprom-retry`. The [harness diff](health-eeprom-retry.diff) applies to temporary Python sources. Run `python3 -B offline/check_eeprom_retry.py` to check the [trace](health-eeprom-retry.ndjson.gz) and eight negative controls without firmware. The replay inherits the earlier synthetic inputs, service failures, clock model and peripheral limitations. No live requests are made.
