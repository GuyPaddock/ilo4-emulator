# First fan retry with populated records

The [first fan wait](volume-fan.md) expires. HEALTH's parent and the fan worker both retry `pwrmgr_api` and receive 138 again. The worker still owns semaphore 87 when it blocks on its own timer. No fan-output or release site was observed.

## Evidence

The [4,652 events](volume-retry.ndjson.gz) cover 503 resumptions, 360 direct switches and 143 idle deliveries. The checker matches the previous switch to the first resumption. It follows the fan's caller through `0x392f0` separately from the parent. After operation 70 on handle 407, the fan blocks directly into Idle. The empty-platform run switched to a peer here. Partition 20 retries hostService before partition 17 retries iLOService on this schedule. The iLOEvents receiver obtains references 274 and 106.

| Observed point | Q32 seconds, raw ticks |
| --- | ---: |
| First wait begins | 447924699100 |
| First requested deadline | 448461570012 |
| First delivery across that deadline | 448461574307 |
| Delivery after rearm | 448461578602 |
| Next requested fan deadline | 448998445219 |
| Pending I²C deadline | 452108276419 |

The first interval is 2²⁹ ticks or 125 ms. The last modeled sample takes 984 µs. The delivery is 4,295 ticks beyond the deadline, about 1 µs. The timer object is still `0x229f2840`. The fan `0x229ee000` holds the semaphore at `0x22a27840` at depth one. The record digest and register list agree at both waits. These are observations at boundaries. The modeled grid cannot measure physical scheduling latency or establish PWM cadence.

## Which I²C client is waiting?

The [observer](../../offline/volume_retry.py) checks reciprocal request links, task waits, namespace slots and timer state at both waits. The partition 25 EEPROM request is paired with the partition 9 worker. The real-time clock client is still queued. Reusing the empty-platform order would reverse their roles. The worker's timer 47 still has about 849 ms left at rearm. The [next trace](volume-i2c.md) follows that timer. The overlap alone does not establish a dependency between the EEPROM result and power-manager publication.

## Reproduction

The [harness extension](volume-retry.diff) uses the same synthetic platform and modeled peripherals as the preceding checkpoint. The [checker](../../offline/check_volume_retry.py) verifies the recording and rejects 28 mutations. The second command uses the [reference environment](health-retry-clock.md), including the queue tests and preceding checks.

```sh
python3 -B offline/check_volume_retry.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-retry
```
