# Populated HEALTH through the first PECI timeout

In the [populated cold run](volume-peci.md) the parent submits a request to IODPECI. We supply no device completion. The [continuation](volume-timeout.diff) follows the scheduler until the stock kernel delivers the timer callback, HEALTH removes the outstanding request and the parent yields. The 16 KiB table still matches its released digest. The register fields are 16–21 followed by zero in the synthetic seventh record. No temperature was obtained. The [next replay](volume-fan.md) continues through the second timeout to the first fan wait.

## Device wait and timeout

| Observation | Result in this run |
| --- | --- |
| Clock | 43,317,294 to 43,817,295 simulated µs. The deadline is exactly half a Q32 second after submission. |
| Scheduler | 1,246 resumptions, 691 task switches, 553 idle deliveries and two same-task continuations after queue registrations. |
| Modeled advance | 499 steps of 1,000 µs, one of 948 µs and 53 single µs steps. The last delivery is 4,295 Q32 ticks past the deadline. |
| Native callback | The kernel writes a 76-byte frame at `0x0a156bc8` in HEALTH's stack. The [empty branch](peci-timeout.md) used a different virtual prefix. Both resolve to page `0x22928000`. |
| Cleanup | The timer queue is empty while the device node remains outstanding through operation 61. After operation 190 the device queue is empty. Operation 168 restores PC `0x1780a28` and SP `0x156c14`. HEALTH translates 209 to 4, restores priority 127 and switches to partition 6. |

The idle grid and simulated board counter determine when delivery is possible. This run measures neither physical latency nor the fan controller period.

## Cross-task evidence

During [SMIF initialization](volume-smif.md), partition 45 looks up iLOEvents on 87 and waits on 85 after passing a reference to partition 25. The [observer](../../offline/peci_notification.py) checks that the same endpoints, owners and queued receive still exist when HEALTH submits its device wait. Later the event worker sends 22 bytes on its transferred handle 160. The kernel pairs the descriptors at `0x1600ed60` and `0x14005e18`. The copy observer checks both mappings and the message digest. A handle from the empty schedule would identify the wrong route here.

The checker accounts for seven queued PMCI transfers, 49 queued feeder transfers, 204 direct PMCI transfers and 267 replies. Two additional direct GPIO requests of 12 bytes each receive 515-byte replies. The second uses two modeled tagged reads. The RTC request and reply are 4 and 60 bytes respectively. The separate I²C request on 94 is queued without an observed completion at this stop.

This path retains the synthetic platform records, isolated naming, modeled CHIF layout, GPIO inputs and peripheral behavior from the preceding checkpoints. No live controller or host device is involved.

## Reproduction

The [checker](../../offline/check_volume_timeout.py) compares the [11,452 observations](volume-timeout.ndjson.gz) to their predecessors and exercises 29 single-field mutations. The second command also runs four isolated endpoint tests and rebuilds the cold schedule using the [pinned inputs](health-retry-clock.md).

```sh
python3 -B offline/check_volume_timeout.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-timeout
```
