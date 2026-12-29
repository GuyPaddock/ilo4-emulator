# Beacon workers through the next fan retry

The kernel selected the HEALTH parent and then the fan task when **timer 407 expired at 556554154411 Q32 ticks**. Both looked up `pwrmgr_api` and received 138. Both callers consumed the result after a switch through partition 44. They requested another 125 ms on timers 66 and 407. The fan record is still `0x229f2840`. Its new deadline is 557091025323. At the end of these [1,644 events](beacon-retry.ndjson.gz) the power manager's own timer 47 still has **223.988 simulated ms** left. There is no PWM dispatch here.

## What the countdown measures

Fan task `0x229ee000` already exists and runs. The [deadline checker](../../offline/check_fan_deadline.py) follows its timer across task switches. Each second is 2³² ticks, so the interval in milliseconds is `1000 × (deadline − now) / 2³²`.

| Event | Clock in ticks | Fan deadline in ticks | Time left |
| --- | ---: | ---: | ---: |
| [Notifier selected](beacon-start.md) | 556433895327 | 556554154411 | 28 ms |
| Last sample before expiry | 556549859444 | 556554154411 | 1 ms |
| Expiry | 556554154411 | 556554154411 | 0 ms |
| Fan waits again | 556554154411 | 557091025323 | 125 ms |

The next fan deadline precedes the [power manager deadline](power-delay.md) by 98.988 simulated ms. Timer expiry makes a task eligible to run. The scheduler still needs to select it, and the power manager may perform more work before registering the service. The first PWM command needs its own observed dispatch. These times cannot estimate the remaining development effort or physical boot time.

## Resolving the lookup discrepancy

A control run from [notifier selection](beacon-start.md) reproduced the cursor mismatch. The old observer predicted a missing service and an end cursor of `0xec3c`. The actual cursor was `0xed24`. The [Python observer changes](beacon-retry.diff) enable the existing live directory check for these simulated clients. The observer reads the registration and reciprocal endpoints before the call. It compares the native response, slot ownership, cursor and page after the call. It supplies no success code or reference.

| Client | Local service | Handle | Endpoint |
| --- | --- | ---: | --- |
| Notifier | secmgr_service | 288 | `0x2637f940` |
| Listener | beaconService | 289 | `0x2637e9c0` |
| Notifier | beaconService | 292 | `0x2637e9c0` |
| Beacon parent | secmgr_service | 293 | `0x2637f940` |
| Partition 44 parent | webconfig | 150 | `0x2637fe00` |

The notifier uses its returned handle to send a 16,456-byte request. The copy reaches the partition 19 worker while the scheduler selects the listener. The [checker](../../offline/check_beacon_retry.py) pairs this transfer with its 1,880-byte reply. It also checks completion of the previous checkpoint's pending webconfig request.

## Worker and memory observations

- Eight dispatch tasks block on semaphore 145. The observer walks the native wait tree at each insertion, checking task identity, priority, state, backlinks and count. Separately, the beacon parent blocks on semaphore 287 while the notifier owns it at depth one.
- Partition 33 adds four private mappings to the preceding 49. The [stack observer](../../offline/beacon_buffer.py) follows seven calls on handle 290. A 7-byte buffer and subsequent descriptor updates share a page. The next descriptor starts four bytes before that page. The observer checks the native mapping, descriptor pair, initial copy stores and allowed update offsets across both pages. It compares all bytes outside those updates. It does not establish the meaning of every reply byte. All exchanges are local to the emulator.
- The parent suspends itself and a worker registers `bdispatch`. The listener requests a five-second timer. This application wait has no connection to the separate fan-hold policy.

## Timing and checks

The first three clock samples occur while partition 40 runs. The next 25 occur in partition 44. Each uses the existing 40-million-instruction budget and a modeled 1 ms callback. The scheduler selects the poller after the next native supervisor call. Two of the 28 calls are operation 90 on handle 4. The others are operation 69 on handle 6. One partition 44 turn reaches service index 526 before its sample, which exceeded the old 256-call limit. The emulator allows up to 1,024 calls in that turn. No extra time is credited for supervisor calls.

Run `python3 -B offline/check_beacon_retry.py` for the saved events and 14 negative controls. Run `python3 -B offline/check_fan_deadline.py` to follow the fan and power waits across 42 recordings. Use the [cold runner](health-retry-clock.md) with `--through-beacon-retry` for continuous execution. This schedule measures simulated time only. The next wakeup cannot establish when the power service will become available.

## Exploratory continuation outside the recording

A temporary continuation reached a new partition 44 lookup of `IODNETCFG` by task `0x25e86000`. Its request and output slot were on adjacent stack pages. The namespace had 395 slots before the call. The observer stopped on the next operation 152 via handle 5 at a descriptor read from `0x1811b010`. Check the task, receiver, translated page and descriptor ownership there before accepting another transfer.

Reaching this point required several experimental observer changes. The partition 25 caller retained an FYI mapping without a fresh read in the same turn. One runnable peer needed another instruction slice before its supervisor call. A partition 44 transfer crossed the filesystem receiver's page boundary and a repeated service call selected the server directly. These observations need separate checks. They do not extend the verified clock interval above.

## Reproduction result

A fresh run from stock startup matched all 553 buffer events, 2,448 beacon startup events and 1,644 retry events. The retry checker also rejected all 14 altered cases.
