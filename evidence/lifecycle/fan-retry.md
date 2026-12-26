# The fan retries power-manager discovery

The [startup checkpoint](fan-startup.md) ends with the newly scheduled fan task waiting on timer 407. This [4,536-event continuation](fan-retry.ndjson.gz) follows the original task through its first wake, second unsuccessful lookup and second wait. The parent and fan are both waiting for power-manager service discovery. **The 125 ms delay measures a directory retry. It gives no fan-control period.** The cold run still has no PWM dispatch.

## What ran

| Native actor | Observation |
| --- | --- |
| HEALTH parent | The first lookup returns 138 inside the constructor. Saved returns include `0x83544`, `0x3f04c` and `0x157ac`. Timer 66 is reused for a 125 ms delay. |
| DIMM workers | The scheduler selects priority-126 `DIMM TSOD bbx` and `DIMM SPD bbx`. TSOD obtains BLACKBOX reference 408 through a one-slot extension of the existing object table. SPD reads the modeled selector and arms timer 409 for one second. TSOD later waits 81 seconds on timer 410. |
| Other peers | The GPIO worker changes the modeled latch from 128 to zero. The `mc_poll` task exchanges BLACKBOX messages and offers two endpoint references to the event provider. |
| Power manager | Partition 20 task `0x23990000` retries `hostService`, receives 138 and blocks on timer 47 for another 125 ms. The separate brownout child is not the caller. |
| Fan | The timer deadline arrives after exactly `1 << 29` Q32 units. The fan resumes through the shared retry path at `0x1881864`. Its saved returns include `0x83544` and `0x392f0`. The directory returns 138 for `pwrmgr_api`. The guest sees the result at `0x18818bc`, rearms timer 407, blocks and yields to the parent. |

At each intervening dispatch boundary the model checks the original type-9 semaphore 87, depth one and the fan as owner. The timer deadline comes from the kernel record. Before expiry the fan remains blocked. The two fan turns use the same timer record and the same simulated timestamp. No monitored thermal, output or release site executes during this continuation. Boundary checks alone cannot rule out an unobserved change inside a turn.

## Why the service is missing

The power-manager retry and the subsequent lookup return have the same saved caller chain. After the common client frames, the return addresses in partition 20 are `0x59570 → 0x1d544 → 0x3eb04 → 0x22704 → 0x10630 → 0x17a3ee4`. The initial task called `0x22648` at `0x1062c`. That routine called the brownout setup at `0x22700`. The host call is still nested inside it. The task has yet to return to `0x10630` and reach the later power-manager constructor setup at `0x10660`. This explains why simply continuing the same retry loop does not supply that service.

**Isolated ARM checks.** Both argument setups at `0x104e0` and `0x10660` in `pwrmgr.elf` prepare a priority-127 task at `0x10070` with an 8 KiB stack. On a separate mapping the service setup loads `pwrmgr_api`, handler `0x1a2a0` and lengths 484 and 1,096 at `0x1881164`. The check skips logging, a name check and an event wait. Its purpose is to identify the endpoint. It does not demonstrate successful registration, completion of the wait or execution of the earlier alternative constructor on the cold path.

In `svcsHost.elf`, the call at `0x100c8` prepares `hostService_VCom` with entry `0x10c18`, priority 127 and a 4 KiB stack. Running that entry separately reaches the same service interface with name `hostService`, handler `0x10660` and lengths `0x1108` and `0x110c`. These addresses are partition-local. The matching numeric address in the power manager refers to different code.

**The next blocking lookup is `iLOService`.** In the continuous replay, partition 17 receives 138 for this name. Its saved returns after the common frames are `0x23894 → 0x17138 → 0x1720c → 0x1729c → 0x15ba0 → 0x15f00 → 0x100b4 → 0x17a3ee4` both when retrying and on lookup return. This places the wait inside the call at `0x100b0`, before the initial task reaches `0x100c8`. That blocks this path to the host constructor. It does not prove every other possible publication path is blocked, or that the downstream constructors will succeed when this lookup returns zero.

**Next observation.** The `svcsILO` messaging task at `0x240a6000` sent an [EEPROM acknowledgement poll](health-rom-reply.md). The same partition 9 worker later [blocked on timer 47](peci-timeout.md). Its last recorded deadline is 20.019 simulated milliseconds after the fan retry, before the next 125 ms fan timer. Neither task resumes in this continuation. Follow that timer and the outstanding request before assuming that publication needs a modeled success. The earlier deadline does not guarantee a wake or a successful response.

The [next replay](eeprom-queue.md) resolves the ownership question. The RTC request is in service and the EEPROM poll with count eight is queued behind it.

**Open dependencies.** Establish whether the `iLOService` entry can be published on this schedule. Even if the services become available, the two platform ranges remain empty on the [modeled reload branch](health-reload.md). No successful directory result or populated thermal table was injected here.

## Emulator boundaries

The [ordered diff](fan-retry.diff) changes the Python replay. The earlier reload and network observers finish before this new use of timer 66. The scheduler still selects tasks, and the guest constructs its requests. The emulator checks the TSOD stack descriptor and translated source pages, the two logging clients’ reply pages and the event provider’s pending request. The stack observer reads saved APCS frames through the current translation tables.

The replay inherits the earlier synthetic board state, peripheral busy behavior, failed host transport during reload and empty headers. The SPD worker uses the same modeled zero sample at physical `0x80200070` as the drive worker. The GPIO latch is simulated. The existing idle sampling model caps each busy interval at the fan deadline. This establishes behavior on one modeled schedule, without reproducing physical timing or server thermals.

## Reproduction

Use the [cold replay prerequisites](health-retry-clock.md). The first command checks the archived observations. The second runs the stock code, isolated service argument checks and prerequisite checkpoints.

```sh
python3 -B offline/check_fan_retry_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-fan-retry
```
