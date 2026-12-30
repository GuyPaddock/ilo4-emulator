# Populated cold startup through the first fan wait

The native HEALTH parent constructs the fan task. The scheduler dispatches it at `0x390d0` with the platform table retained from [reload](volume-events.md). The worker acquires semaphore 87 and writes two zero bytes in each of seven records. It then waits on timer 407 after a failed power-service lookup. **No PWM dispatch was observed.**

This is stock ARM execution under the exploratory board model. The [continuation](volume-fan.diff) starts from the same cold schedule as the [first timeout](volume-timeout.md). The isolated fan fixture is never entered.

## What the worker sees

| Observation | Evidence |
| --- | --- |
| Registration | The HEALTH parent calls `0x3efac` from `0x157a8`. The handler receives four references, 399–402. The kernel activates handle 388 at priority 127. The first scheduled entry and call match the prepared frame. |
| Semaphore | Publication at `0x64468` records handle 87 at `0x22a27840`, initially unowned. The task acquires the same object through operation 153 at `0x39114`. |
| Mode and ranges | Mode 2 at `0x391c0`. The counts at table offsets `0x1f48` and `0x1f4c` are both zero. These belong to [earlier initialization ranges](fan-startup.md#what-the-platform-counts-mean). The separate count at `0x1f50` is seven. |
| Record stores | Instructions `0x33214` and `0x33220` write bytes 92 and 93 of each indexed type-3 record. The first address is HEALTH-local `0x1910bc`. All 14 writes target physical page `0x2295d000`. Those bytes already contain zero, so the four-page digest is unchanged. |
| Output probes | None of the monitored thermal, output, register-dispatch or release sites is reached. A zero stored in a fan record is insufficient evidence that a physical fan received a zero command. |
| Wait | The fan and parent both receive 138 for `pwrmgr_api`. The fan arms timer 407 for 2²⁹ Q32 ticks and the scheduler selects the parent. At the wait, 85 and 86 are free while 87 is owned by the fan at depth one. |

The table retains register fields 16–21 followed by zero in the synthetic last record. Seven stores per field do not establish seven hardware channels. The [earlier isolated output test](iml-trial.md#what-another-fan-pass-could-establish) examined modes 1 and 3. Neither predicts the subsequent mode decision here. The 125 ms service retry says nothing about steady-state fan cadence.

## What happens before registration

The [recording](volume-fan.ndjson.gz) contains three consecutive reports.

* **4,433 observations** cover the second PECI request, 775 resumptions and CPU activation. Queue sources 308 and 312 match [the earlier CHIF registrations](volume-chif.md) for channels 18 and 16. With no device completion the second callback uses `0x06156bc8`, the same physical stack page and frame contents as the first. The simulated counter advances 500,001 µs to 44,317,296. HEALTH checks the remaining domain slots before creating the CPU task.
* **461 observations** follow CPU and memory-related work through activation of `drvtemp`. The original [thermal-worker checks](thermal-workers.md) apply to this schedule too.
* **2,301 observations** include five child registrations, the two millbrook replies and 67 parent log exchanges. Each submission is matched to the reply descriptors. Only lengths and digests are kept for the 4,164-byte messages. Their contents have no assigned thermal meaning in this test.

## The power service dependency

During [SMIF startup](volume-smif.md), partition 20 task `0x23990000` launches the separate `brownout` child. The launching task receives 138 for `hostService` four times in that trace and four more times in each PECI wait. Each retry requests 125 ms on timer 47. In each device wait one retry enters Idle directly. Both use the same timer record. The fan's own timer 407 is a different object.

On the **empty-platform schedule**, the [power manager eventually resolves hostService](power-host.md), [publishes pwrmgr_api](power-registration.md) and [answers the fan and parent](fan-power-trial.md). Those events identify a path to follow here. Neither registration nor either successful exchange has been seen yet on the populated schedule.

## Model and remaining work

This branch retains synthetic storage, naming and CHIF layout, modeled board and GPIO reads, simulated peripheral writes, the idle-clock grid and missing PECI completions. Only the six register primitives in the synthetic fan records come from a [captured diagnostic table](../approved-ilo-reset/fan-info-p.txt). No physical temperatures or RPM are inferred. The observer maps the released page from its existing translation and checks the first store at the unmapped access, then checks every following store on the page. It never supplies fan duty values to the worker.

The [first rearm](volume-retry.md) and [next six retries](volume-i2c.md) retain the lock at the sampled boundaries. The mode decision and independent channel count at the output loop remain unobserved. A live inventory cannot by itself supply an iLO task's missing service registration.

## Reproduction

The [checker](../../offline/check_volume_fan.py) uses the recorded predecessors and rejects 31 changes before comparing the three reports. The second command checks the original semaphore publication from startup and runs the preceding checkpoints using the [pinned firmware and Python environment](health-retry-clock.md).

```sh
python3 -B offline/check_volume_fan.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-fan
```
