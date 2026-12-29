# Power manager waits after three GPIO calls

**The next fan retry is due about 474 simulated ms before the power task's timer.** This compares deadlines. Neither expiry nor a new `pwrmgr_api` lookup occurs in the [14 turns and 78 events](power-delay.ndjson.gz) after the [second GPIO reply](uhci-power.md).

## Scheduled execution

The USB parent activates `UHCI List Walker` on handle 192. The selected worker enters at `0x17d88` with priority 202. It reads the board word already used by [PECI](peci-start.md). The [peripheral model](../../offline/power_delay.py) records four halfword stores to `0x80400028` with values 0, 1, 128 and 0. It discards them and supplies a synthetic zero for a subsequent **32-bit** read. The final halfword cannot establish full-word readback. The task blocks on driver `IODUHCIWALKER` via handle 205. The USB parent's separate timer 61 has about one simulated millisecond remaining.

The power task uses the same GPIO records and handle 94 for its third request. Its payload selects offset `0x4b`. The GPIO worker issues a byte store of zero, discarded by the model, and returns 515 bytes. A different client then uses the receiver. The iLOService worker now has receive 68 paired and 67 queued, reversing the earlier roles. The scheduler selects the power task.

The [extension](power-delay.diff) checks the operation 70 argument on the power task's stack, then links the type-7 timer to the subsequent operation 153 wait. Both clock reads agree. The interval is `0x7fffffff` Q32 units, one unit below half a second.

| Replay observation | Q32 units |
| --- | ---: |
| Clock at the power timer arm and wait | 555,368,691,897 |
| Fan timer 407 deadline | 555,480,219,314 |
| Partition 20 timer 47 deadline | 557,516,175,544 |

At this checkpoint the [fan check](../../offline/check_fan_deadline.py) finds 25.967 simulated ms to the pending fan deadline and no intervening fan dispatch. Timer 47 here belongs to partition 20. Partition 18's timer with the same handle is independent. Other tasks can run during both waits. The [USB listener continuation](usb-listener.md) advances the clock again. The standalone deadline command below follows the latest trace. The power delay checker stops at this checkpoint.

## Separate ARM evidence

The [isolated call check](../../offline/check_power_sleep.py) begins at the [earlier caller](fan-retry.md) at `0x3eb00`. It reaches the host helper with key `CQHDVX` and a count initialized to eight. Using distinct marker bytes and counts 0, 2, 3 and 8, the argument setup calls the helper at `0x71880` for offsets `0x49` and `0x4a`. A count greater than two adds `0x4b`. The test skips the host and GPIO callees. It cannot establish the exact count returned by the scheduled host call.

At `0x1d584` the code sets byte `0xad560` to one, then passes 500,000 microseconds into the shared sleep routine. Its conversion matches the scheduled interval. The separately exercised continuation clears that byte. Its purpose and the scheduled return remain open. No service publication or first PWM command follows from this isolated test.

### What to watch when timer 47 expires

The probe restores the caller registers saved at sleep entry and starts at the return site `0x1d590`. It supplies no timer event. ARM code restores the parent frame and reaches `0x3eb04`. All four lengths take the same branch for a given [modeled selector](../../offline/provider_rtc.py). The read at `0x21230` requests four bytes at `0x1f02070`. The continuous replay already checks the mapping to physical `0x80200070` for this task. A sample of `1 << 24` leads to `0x719f0` with index 4 and a stack destination. Zero leads to `0x5d598` with index 2.

Five separate ARM runs begin at `0x3eb40` on the zero branch. These cases predict the next dependency without assuming the scheduled task's table contents.

| Starting state in the isolated mapping | First observed call boundary of interest |
| --- | --- |
| Original zero word at `0xb95d8` | `0x1882118` with `xeplat_service`, lengths 12 and 40 |
| Synthetic word 1, bit 2 set at table base `0x8fb4c` | `0x7cb48` directly after the first test |
| Synthetic word 1, bit 80 alone set | `0x7cb48` after the second test |
| Synthetic word 1, all tested bytes zero or only neighboring bits 3 and 79 set | `0x188223c` with `iLOService`, request word 11 and length 268 |

The tests stop before those calls execute. At the scheduled wake, observe the actual guard and table reads before choosing which dependency to investigate. No flags or table values from these probes enter cold startup.

## Reproduction

Run the [cold replay](health-retry-clock.md) with `--through-power-delay`. The runner includes the earlier checkpoints and isolated ARM cases. For archived verification only, run

```sh
python3 -B offline/check_uhci_trace.py
python3 -B offline/check_power_delay.py
python3 -B offline/check_fan_deadline.py
```
