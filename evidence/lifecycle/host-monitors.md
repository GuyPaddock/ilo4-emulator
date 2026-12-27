# From hostService registration to host parent suspension

After [registration](host-service.md), partition 17 continues initializing. It completes five additional 268-byte exchanges before starting the expansion-bus monitor. The host parent eventually suspends itself through operation 98 and the scheduler selects `post_mon`. That child has already resolved the original iLOService endpoint on handle 206. This checkpoint stops before its first request. Partition 20 has yet to demonstrate successful hostService acquisition and HEALTH has yet to issue a cold-start PWM command.

## What the scheduled ARM trace establishes

- **Service rotation.** The paired receive alternates through handles 68, 67, 68, 67 and 68. Its sibling remains posted. The two workers trade positions on semaphore 233. For each of the first three requests the scheduler selects `p84_pwr_mon` before the service worker. For the last two it selects the worker directly. The observer checks both full destination pages and every payload word for each exchange.
- **Concurrent logging.** The host power monitor sends five 4,164-byte messages to BLACKBOX. The replies contain eight bytes followed by four bytes each. The receiving task, the task selected next and the number of bytes transferred are separate observations. The verifier checks the actual source descriptor, destination data, count and record ownership. Three ROM service exchanges from another task in partition 25 overlap this work.
- **Priority.** The host parent activates `expbus_event_monitor` through handle 169. Operation 54 switches directly from the priority-127 parent to the priority-190 child at local entry `0x19dd4`. It starts `eBrake` at the same higher priority. Both acquire distinct references to the same IODEXT object. The second child blocks on semaphore 171. The task name alone provides no evidence of a thermal emergency.
- **Object identity.** The monitor registers SMSCInterrupt and CarbArb on handles 181 and 183. The checks follow their semaphore bodies into directory slots 212 and 213 and validate subsequent lookups on handles 182 and 184 against the respective broker records. The registration observer records the names only. Stock code supplies and processes the complete original messages.
- **Modeled input.** The scheduled device discovery monitor reads the existing synthetic zero selector at `0x80200070` from PC `0x23340`. The [stock catalog check](region-catalog.md) corroborates its containing page. Its real value and physical effects remain unverified.

## Reproduce

The [590-event trace](host-monitors.ndjson.gz) concatenates 64 scheduled turns after the registration reply. It excludes the outer runner's summary rows, which are checked separately at earlier checkpoints. The [extension](host-monitors.diff) applies only to the temporary emulator source tree. No additional live input is required.

```sh
python3 -B offline/check_host_monitors.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-host-monitors
```

The first command checks saved events and 13 negative controls. The second runs all prerequisite checkpoints and compares the new trace with the saved one. It also compares the assembled runtime region expectations with the static kernel catalog.
