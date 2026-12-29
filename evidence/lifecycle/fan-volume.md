# Cold HEALTH startup with a populated fan index

**Result.** The stock UEFI task finds the modeled platform records and returns their location through the native kernel exchange. HEALTH copies all 1,008 bytes, builds the six-channel index twice and retains it while waiting for iLOEvents. This exploratory branch stops **before the reload locks are released**. The [longer fan-worker replay](engine-resume-trial.md) runs with empty storage. Neither run has produced a scheduled six-fan PWM command.

## Where the paths diverge

The [new branch](fan-volume.diff) forks from the same cold checkpoint as the [three existing reload cases](health-reload.md). Its [recording](fan-volume.ndjson.gz) contains 1,637 events, including the same first 131 as the empty branch. The first difference is the simulated storage reply. No task context, fan count, index offset, initialization flag or successful UEFI result is supplied to HEALTH.

| Observation | Empty storage with failed host transport | First platform record set present |
| --- | --- | --- |
| First keyed lookup | Three misses and three 100 ms waits | Match on first scan, no retry |
| Second keyed lookup | Three misses and three 100 ms waits | Same volume contents, different key, three misses and three 100 ms waits |
| Channel count at first iLOEvents wait | 0 | 6 |
| HEALTH caller | 0x699cc requests event 126 | 0x64a24 requests event 127 |
| Locks 85, 86 and 87 | Released | All owned by HEALTH |
| Modeled counter at wait | 9,077,042 | 8,777,042 |

The occupied case has yet to reach the host request, the return to 0x69658 or the later event 126. Timer 66 belongs to service discovery and has five seconds remaining. This wait is independent of the fan worker's timer 407 and the proposed hold duration.

## Storage and mapping evidence

The [read model](../../offline/fan_volume.py) supplies three sparse responses of 64, 24 and 28 bytes to the UEFI client's existing simulated storage boundary. They contain a synthetic catalog with one entry. The two lookup keys are checked against pinned bytes. Subsequent volume positions read as empty. The model verifies the packet form and exact ordering of both the catalog and data reads. It exposes no backing device or programming operation.

The original scanner computes the data location 0x800070, length 1,008 and check byte 82. These describe the fixture only. The kernel copies a 152-byte reply into the original stack page. HEALTH reads the same bytes after dispatch, then issues fifteen 64-byte requests and one 48-byte request. The [record constructor](../../offline/fan_records.py) uses the six register primitives from both captured tables. It supplies synthetic framing, identifiers, one final global slot and a terminator. The scheduled case omits the [isolated probe's duty and group markers](fan-index.md). It contains no calibrated curves, sensor inventory or validated thermal demands.

HEALTH first observes count zero at local 0x190f50. Its first write to the data page is at 0x1782d24. The index clear at 0x1782b98 touches the two preceding pages. The observer checks the active page translation, access type, size, expected local address and lock ownership. Each later read of the data page at 0x9c668 is admitted read-only. The original index builder runs from both 0x64860 and 0x649ec. The first call uses virtual prefix 0x18000000, the second 0x04000000. Both use physical pages 0x2295b000 through 0x2295d000.

For each build the [checker](../../offline/check_fan_volume.py) compares all 25 observed count and offset stores. It checks both native returns, the data bytes in backing memory and the final table while the timer is linked. The physical range starts at entry 1 and contains six channels. The eighth offset, including the header, points to the separate final record. These observations establish index construction in this fixture. They do not establish a complete DL380 platform configuration.

Removing the first scan delay also changes peer scheduling. The recorded BLACKBOX sender pairs with the same worker while the scheduler selects another partition 34 task. The copy completes during the partition 26 turn. The observer admits the specific additional task identities and retains the original copy checks.

## What remains open

A separate observation at 0x7e45c before lookup saw a 40-byte message with word 0 equal to 4 and word 7 equal to 127. The [isolated client test](../../offline/check_volume_reader.py) reproduces this layout through lookup failure, a modeled delay return and a synthetic handle. It checks the descriptor for operation 152 and separate send outcomes 0 and 58. This differs from the type-2 message for event 126. No handle or timer return is injected into the scheduled case.

Next follow the actual event provider until it services this earlier request. Keep all three lock owners and the indexed physical pages under observation. Verify event delivery, the reload return, lock release, fan creation and subsequent channel stores on this same schedule. The [existing event replay](health-events.md) begins with different lock ownership and a later clock. Its handles and timer sequence cannot simply be reused.

## Reproduce

From a clean post-publication bundle with the pinned stock input and Unicorn environment, run

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-fan-volume
```

The runner also verifies the original wait, retry and empty cases. The isolated scanner tests skip the two board feature checks and vary the volume and file keys independently. Fourteen malformed requests must leave the read cursors unchanged. The isolated event tests skip task-name lookup and logging. For archive-only checks run `python3 -B offline/check_fan_volume.py`. The checker rejects seven trace mutations.
