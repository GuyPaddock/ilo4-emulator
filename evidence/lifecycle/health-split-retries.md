# HEALTH can lose the CPU before reading the service lookup result

The [previous replay](health-eeprom-retry.md) stopped during HEALTH's eleventh wait for the internal `NetworkService`. The next 13,938 records contain twelve expirations of timer 66 and twelve more lookups. The service returns status 138 each time. The final record starts wait 23. There is no evidence of a network lease, fan task creation or a PWM write in this continuation.

## Where the switch occurs

| Wait started | Dispatches of HEALTH for lookup and sleep | What runs immediately after HEALTH blocks |
| --- | --- | --- |
| 12 | One | Idle |
| 13 and 19 | Two | Idle |
| 14–18 and 20–23 | Two | A runnable peer |

In the eleven two-dispatch cases, the kernel switches away from HEALTH during the directory call on handle 5. The reply is recorded before HEALTH runs again. When it resumes, the stock code reads 138 from the original descriptor plus 20, advances the retry count once and arms timer 66 for 125 ms. The timer was not running during the interrupted lookup. The two HEALTH dispatches have the same address prefix within each pair. The prefix can change between attempts.

The [earlier UEFI reload](health-reload.md) demonstrates a different ordering. Four peer tasks had **already started** their timers before a switch and entered their waits with about 115 ms remaining. Only the first delayed UEFI reply spanned a HEALTH prefix change. This replay checks both schedules separately. No timer operation has been shown to cause an address-space change.

The harness retains the original lookup descriptor through the dispatch gap. The checker joins the lookup, resumed instruction, timer record, saved stack pointer, return PC, deadline and next wake by task. It distinguishes a switch to a peer from a dispatch to Idle. The exploratory reload checkpoint in the trace is the existing observer checking that the locks remain released. It does not signal a new reload.

## Other work during the wait

Before wait 11 expires, partition 49 (PMCI) obtains an `iLOEvents` reference and sends a 40-byte message with an endpoint reference using an alias. The provider replies with value 22. PMCI then reuses that request record for a synchronous send to `GpioService`. The verifier checks the local handle owner, the reciprocal endpoint links, the tagged queue head on the remote endpoint, the back link and the blocked task. It supplies no GPIO response. The meaning of the provider's 22 and the physical GPIO behavior remain unqualified.

## Reproduction and scope

Use [the cold replay](health-retry-clock.md) with `--through-health-split-retries`. The [diff](health-split-retries.diff) applies only to a scratch copy of the Python harness. To check [the archived events](health-split-retries.ndjson.gz) without firmware, run `python3 -B offline/check_split_retries.py`. The checker includes twelve altered-record tests. Exact values and counts are regression expectations for this simulated schedule. They are not bounds on elapsed hardware time or assertions that every possible schedule follows these three cases.

The prior clock, board, storage and host inputs remain modeled. The next dependency is progress of the provider while HEALTH waits. A separate exploratory run reached a partition 25 request for `i:/vol0/logs/iml.log` beyond this checkpoint. That request is outside the verified trace. Its result and any dependency of network publication on it remain open.
