# Populated EEPROM poll returns to the messaging caller

The indexed branch of the [discovery comparison](volume-discovery.md) reaches the return to `VascomMsgSvcIlo` at local PC `0x179c8`. Its result is **1**. The task has yet to execute the instruction consuming that result. At this boundary the fan still owns semaphore 87. There is no observed PWM dispatch.

## What progressed

The [recording](volume-return.ndjson.gz) adds 112,933 events and five snapshots. The [checker](../../offline/check_volume_return.py) joins the first 16,175 events of attempt five from the previous window before calculating durations. All five attempts together span 15.137 simulated seconds. Only 13.163 seconds are new. The earlier observation window ended inside attempt five.

| Counter transition | New events | Whole attempt, simulated ms | Fan retries | HEALTH parent | Power parent | Host parent |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 to 4 | 9,612 | 3,027.321 | 24 | 24 | 24 | 24 |
| 4 to 3 | 25,592 | 3,027.333 | 24 | 24 | 25 | 24 |
| 3 to 2 | 25,842 | 3,027.334 | 24 | 24 | 24 | 25 |
| 2 to 1 | 25,359 | 3,027.331 | 25 | 25 | 24 | 24 |
| 1 to return | 26,528 | 3,027.362 | 24 | 24 | 24 | 24 |

Each client makes 121 attempts over the five complete intervals. The fan and HEALTH parent still receive 138 for `pwrmgr_api`. The power and host parents receive 138 for `hostService` and `iLOService` respectively. The directory samples preserve the three positive control endpoints and show none of the three requested names. These are discrete observations. At every snapshot the lock records and table digest match the preceding indexed window, including the six captured assignments and the synthetic seventh record.

The I²C transport returns zero. Each reply has status 29 under the simulated device model. The messaging client requests a five-millisecond delay on its timer 214 after each status read. Most of each interval elapses before that delay. On the final attempt the saved stack unwinds to the original caller instead of issuing a new send. This matches the result on the [empty-platform path](eeprom-return.md) despite different task interleavings. It says nothing about the condition of a physical EEPROM.

## Schedule-specific checks

* The partition 25 IdleTask sends a filesystem request before the observed NetworkService reply to the DHCPv6 client. Its activation, priority, handle, request and receiver establish ownership independently of that reply. The local network exchanges do not show an external lease.
* The RTC callback uses virtual address `0x14002b34` with descriptor `0x225a6ffe`. The ERS callback uses `0x0a1fec34` with descriptor `0x24e13ffe`. The [continuation](volume-return.diff) checks the task, stack bounds, saved frame, register arguments and physical backing before exposing either alias.
* VRD queues behind BLACKBOX on the original GPIO receive object. The earlier window had the opposite order. Operation 59 on the receiver completes the queued request transfer. The same mapped page handles successive index clears and sequences of two and 128 modeled reads. The checker follows each 12-byte request to its own 515-byte reply.
* Across the five full intervals the checker follows 23,023 resumptions and 6,202 switches. Four filesystem replies resume the same worker without an intervening switch or clock delivery. The backup directory reads and partition 9 logger burst seen in the empty reference are absent here. Retained handlers for those paths have no populated coverage in this interval.

## Evidence boundary

The original ARM instructions, context changes and IPC drive the observations. The populated records, board inputs, GPIO sample values, I²C device behavior and time source remain models. No success code is supplied to the messaging caller. The simulation neither measures physical elapsed time nor exercises the downward hold.

The next dependency is the caller's synchronization child and publication of `iLOService`. Require the populated task's own activation, registration and successful lookup by the host parent. A publication on the empty schedule cannot establish any of these.

## Reproduction

The first command checks the archived reports and 25 negative controls using the standard library. The second uses the [pinned environment](health-retry-clock.md) and the unmodified reference. It starts cold with indexed GPIO input and checks the original incoming history before comparing all five reports. The earlier zero-input control remains available with `--through-volume-discovery`.

```sh
python3 -B offline/check_volume_return.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-return
```
