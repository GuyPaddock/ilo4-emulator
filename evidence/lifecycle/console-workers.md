# Console workers and the remaining fan timer interval

**The fan worker has started. Its next lookup can still fail.** The [previous fan selection](fan-rearm.md) ended with status 138 for `pwrmgr_api` and a 125 ms wait on timer 407. After the [console startup](console-start.md) checkpoint, the [continuation](console-workers.diff) adds [3,281 events](console-workers.ndjson.gz). The fan task is neither selected nor observed rearming its timer here.

## What the timer measures

The last eleven idle deliveries advance the observed clock from 555871310446 to 555905683069. Eight modeled one-millisecond samples and three one-microsecond steps span 8.003 simulated ms. The remaining interval to the recorded deadline is

```text
(556017279204 - 555905683069) × 1000 / 2^32 = 25.983 ms
```

Through this point the [deadline check](../../offline/check_fan_deadline.py) follows the timer record and dispatches across 32 recordings. Its default now includes the [timed listener continuation](listener-clock.md). Expiry only makes the task eligible to run. Delivery granularity and scheduling can add delay. A successful lookup, usable platform data and an observed native PWM dispatch are separate milestones. This interval predicts neither the first output nor wall-clock replay time.

The [power manager](power-delay.md) has a separate timer. Task `0x23990000` blocked on timer 47, record `0x23858e40`, until 557516175544. No selection of that task appears in the 11,825 subsequent events. The remaining 374.972 simulated ms puts the scheduled wake about 349 ms after the next fan deadline. A different task also uses handle 47. Checking the owner prevents that activity from being mistaken for a power-manager wake. The power task could still be awakened by another event, and timer expiry alone does not establish service publication.

## Execution and modeling

- The [observer](../../offline/console_workers.py) checks handle 208, view 213, the original shared region and all eight page entries. It compares the entire 32 KiB alias in simulated RAM, exposes only the requested page read-only and observes one byte read followed by an unequal comparison at return to `0x44e8c`. The backing bytes come from the running model. Their correspondence to a physical host remains unknown.
- The text task reads the existing modeled zero sample at `0x80200070` and waits one second on timer 219. The earlier modeled board byte remains zero. Neither input has been measured on hardware.
- The log listener uses the three references returned during startup. Local handle 257 refers to a view with ID `0x5074`. Five ordered stores update the shared page. The replay compares the complete physical and guest pages at supervisor calls through the last store and checks the blocked waiter on semaphore 217.
- Two channel registrations succeed. The console parent completes 131 BLACKBOX exchanges and suspends on handle 4. The recording includes lengths and endpoint identities only for these messages. The final idle delivery follows partition 6 waiting on handle 55. This checkpoint stops there by design.

## Reproduce

Use the [cold runner](health-retry-clock.md) with `--through-console-workers`. To check just the saved events, run

```sh
python3 -B offline/check_console_start.py
python3 -B offline/check_console_workers.py
python3 -B offline/check_fan_deadline.py
```

The [worker check](../../offline/check_console_workers.py) includes eleven negative controls. The entire startup remains exploratory because it depends on modeled board state, scheduling and services.
