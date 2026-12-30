# Populated HEALTH from GPIO submission to the PECI device wait

HEALTH creates the SMBIOS update monitor and BLACKBOX feeder using its own task interfaces. Both enter their stock code. The parent programs a **simulated** PECI device and blocks on IODPECI. The last sample still matches the [released record table](volume-events.md). A completed temperature conversion, a device timeout, the fan worker and PWM dispatch remain beyond this checkpoint.

## How the queue clears

The [preceding checkpoint](volume-interface.md) leaves HEALTH queued while GPIO serves `gpio_mon`. The [continuation](volume-peci.diff) retains the pending request and timer 47. The board counter goes from 43,280,291 to 43,317,294 µs across 287 task resumptions and 46 clock deliveries. At the final delivery the clock is one Q32 tick past the GPIO deadline. The controller reaches the PECI wait without another clock delivery. Partition 6 executes first, waits on timer 55 and switches directly to the GPIO worker. The checker uses the selected task and saved PC to establish the handoff. The immediately preceding timer wait belongs to partition 6.

The repeated busy peripheral can request an interrupt every microsecond. During this interval the emulator uses its existing 1 ms idle sampling model after the busy polling threshold. The checker reconstructs 36 one-millisecond steps, a final 994 µs step capped by the GPIO deadline and nine intervening one-microsecond advances. It delivers the clock through the kernel, which chooses the next task. This choice can change who is ready at dispatch. Neither the order nor the elapsed time is a measurement of physical iLO. A one-expiration-at-a-time development trial ran out of wall-clock time before this wake. Schedule equivalence remains untested.

Both indexed-read branches begin with the original pair, all four waiting clients and the saved HEALTH buffer pages checked. The [empty-table comparison](gpio-index.md) included a fifth caller at dispatch. No BLACKBOX request is in this queue.

| Modeled input | Observed native behavior |
| --- | --- |
| Zero index halfwords | Two reads and a new wait on timer 47. The kernel goes idle. A different timer is due one microsecond later. The VRD pair and all four pending requests remain. |
| Increasing high byte, zero low byte | All 128 index checks succeed. GPIO replies to the earlier VRD client, receives the head request from partition 20 and dispatches that client after replying. The emulator discards the associated board store. |
| Separate first-byte samples of `0xa5`, `0xff` and zero | GPIO copies the corresponding value into the 515-byte response. HEALTH resumes and sends a second read. Only the zero case continues. |
| Second byte `0x5a`, remaining six zero | The parent reads indices 1 through 7 at `0x84800` from the original reply buffer. The second reply was available before the caller consumed it. |

After the second send, partition 34 yields to the PMCI service task. The PMCI device task resolves iLOEvents by endpoint. Its reference differs from the earlier caller’s, but the endpoint, server, receiving worker and receive record agree. The checker compares them before accepting the 40-byte transfer.

## What the PECI wait proves

The replay links the handler transfers and activation of the two children to their first dispatch, entry, stack and service requests. It also follows the platform-name reply and simulated filesystem exchanges. The kernel connects HEALTH's device reference to the original IODPECI object. The final operation 153 blocks with a deadline exactly 2³¹ Q32 ticks (0.5 simulated seconds) after the observed current time. This is a requested timeout. The replay ends before expiry.

The same synthetic platform records, isolated naming and modeled SRAM layout from [service binding](volume-chif.md) still apply. Register assignments 16–21 come from captures. The seventh field is a synthetic zero. The final digest, offsets and count agree at sampled boundaries only.

## Reproduction

The [recording](volume-peci.ndjson.gz) groups both index branches and the three byte comparisons separately from the continuing schedule. Fresh runs check the xeplat message bytes before retaining only their lengths. The [checker](../../offline/check_volume_peci.py) verifies timing, copies, dispatch and record continuity. It rejects 34 single-field changes before comparing the complete recording. The full command uses the [pinned inputs](health-retry-clock.md) and a platform with fork support.

```sh
python3 -B offline/check_volume_peci.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-peci
```
