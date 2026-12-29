# First successful fan power lookup and semaphore release

**Exploratory checkpoint execution.** The scheduled fan worker and HEALTH parent receive separate references to the same power service. Both clients submit command 1 and receive replies. The fan releases semaphore 87 and arms a two-second wait on timer 407. The recorded pass reaches the release site without executing any of the five monitored thermal or output sites. First PWM dispatch remains open.

## What changed after registration

The [cold publication](power-registration.md) ends 20.983 simulated ms before the next fan deadline. The [continuation](fan-power-trial.diff) reproduces the same 872 events from the monitor checkpoint before recording [55 more turns](fan-power-trial.ndjson.gz). It checks the measurement worker's second host exchange, five BLACKBOX deliveries on handle 282 and a kind-67 reference passed through iLOEvents. The kernel allocates reference 421. The emulator supplies the same modeled peripheral inputs and scheduling grid. It never makes a task runnable to advance this experiment.

| Turns | Observation |
| --- | --- |
| 93–139 | The last two clock deliveries bracket timer 407's deadline of 557627922005. At 557628016494 Q32 ticks the kernel selects the fan, about 22 simulated microseconds past the deadline. |
| 140–143 | The fan and parent grow the HEALTH object table from 412 to 414 on the existing leaf. Both consume status 0 at `0x18818bc` for `pwrmgr_api`. The separate `BB_VCOM_MSG_Q` probes still return 138. |
| 144–145 | The fan's request reaches the posted receive. The parent's request queues behind it on the same server. |
| 146 | Both requests and replies complete. The observer checks 121 word stores per 484-byte request and 274 per 1,096-byte reply, all affected pages, paired cursors and references to the published endpoint. |
| 147 | At `0x83544` the fan sees successful transport. At `0x392f0` the caller reads the returned state. Release at `0x3942c` leads to operation 88. The semaphore count goes from one to zero and ownership clears. The call at `0x39458` requests 2,000,000 microseconds. Operations 70 and 153 put the fan to sleep until 566217951086 Q32 ticks. |

The [synthetic lookup cases](../../offline/check_fan_power_lookup.py) use separate Unicorn memory to test queue-only absence, both clients, duplicate names, broken links and a reference aimed at the server side. They exercise the observer. The scheduled run independently checks actual allocation and returned bytes.

## Controlled input comparison

The power task reads modeled board word `0x80200070` at `0x21230`. In the two cases below, bit 25 stays clear. The helper returns to `0x1a4a0` and the handler stores status and state at `0x1a758`. HEALTH compares the state with 1 at `0x392f4` and conditionally stores mode 3 at `0x392fc`. The unconditional branch at `0x39300` goes to release in both cases.

| API read input | Reply status | State | Mode at release | Wait |
| --- | --- | --- | --- | --- |
| Existing zero sample | 0 | 0 | 3 | 2 s |
| [Late bit 24 experiment](fan-power-high.diff) | 0 | 1 | 2 | 2 s |

The [alternate recording](fan-power-high.ndjson.gz) changes only the sample supplied to the two power API reads in turn 146. All 1,465 events match apart from nine fields covering that sample, two selector returns, two reply states, two fan observations and two mode observations. Neither case models a measured board transition. The experiment leaves the monitor's backing state unchanged. An actual transition may involve other workers, interrupts and subsequent reads. No later fan behavior can be inferred from this comparison.

## While the fan sleeps

The [zero-case continuation](fan-sleep-trial.diff) follows [25 more turns](fan-sleep-trial.ndjson.gz) with no additional clock delivery or fan selection. It checks zero ownership after the observed release. The child's reload updates the existing interface observer and its creation method so nested creation uses the actual caller's stack.

| Task | Handle | Entry | Stack pages | Observed |
| --- | --- | --- | --- | --- |
| knc | 416 | 0x32f70 | 1 | Reads the same modeled zero selector at 0x834b4 |
| health | 432 | 0x10fe4 | 4 | Enters and receives 138 for debug_fyi |
| health_power | 456 | 0x14c38 | 2 | Enters and sends an event |
| health_power_on | 474 | 0x14bb8 | 2 | Enters and sends an event |
| health_service | 495 | 0x29214 | 3 | Priority 133 preempts the parent during activation. Calls 0x17a5c90 with priority 127 and entry 0x28a60 |
| health_vc_mon | 517 | 0x28a60 | 1 | Created by health_service and activated. Entry is unobserved |

A longer exploratory child stopped on the service's store at `0x1782b98` to local `0xf010`, with page descriptor `0x229d8ff2`. The next step is to establish the source region, mapping and queue ownership before admitting that access. The register value and page attributes alone do not establish the contract. Subsequent sender activity, the next fan pass and populated thermal inputs remain unresolved.

## Reproduction

From the extracted bundle, use the [stock prerequisites](health-retry-clock.md). First check archived metadata without firmware.

```sh
python3 -B offline/check_fan_power_trial.py
python3 -B offline/check_fan_sleep_trial.py
python3 -B offline/check_fan_deadline.py
```

For fresh runs start `bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --trial-power-monitor` with the configured interpreter. At the first prompt, set `trial_dir` in another terminal to the printed disposable directory. Use the following steps starting from an unmodified trial tree.

```sh
for probe in power-api-trial power-registration-trial fan-power-trial
do
    patch --fuzz=0 -d "${trial_dir:?}" -p1 < "evidence/lifecycle/$probe.diff"
done
PYTHONPATH="$trial_dir/offline/qualification:$trial_dir/offline/recovery" "$REPLAY_PYTHON" -B offline/check_fan_power_lookup.py
```

Enter `run` once. After the child exits, apply the late selector experiment.

```sh
patch --fuzz=0 -d "$trial_dir" -p1 < evidence/lifecycle/fan-power-high.diff
```

Enter `run` again. Compare both logs, reversing the selector experiment before following the zero case.

```sh
python3 -B offline/check_fan_power_trial.py "$trial_dir/trial-1.log" "$trial_dir/trial-2.log"
patch --fuzz=0 -R -d "$trial_dir" -p1 < evidence/lifecycle/fan-power-high.diff
patch --fuzz=0 -d "$trial_dir" -p1 < evidence/lifecycle/fan-sleep-trial.diff
```

Enter `run` a third time. Use the printed log numbers if different. Run `python3 -B offline/check_fan_sleep_trial.py "$trial_dir/trial-3.log"` before `quit`. All three children should exit zero. Raw logs stay in the disposable tree.
