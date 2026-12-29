# Power API task launch in cold and forked runs

**Cold replay.** The [cold observer](power-api.diff) follows the [monitor checkpoint](power-monitor.md) without the interactive hooks. A clean run matched all 528 archived events from the original fork. This reproduces task launch under the same modeled inputs. A [later cold checkpoint](power-registration.md) observes service publication separately.

## Evidence

In a child of the checked trial parent, the [observer](power-api-trial.diff) follows 48 more dispatches. The log shutdown child on handle 146 executes operation 55 on itself and enters state 4. Four idle clock deliveries advance simulated time by 2.002 ms. The power parent reaches `0x10660` and sends a filesystem request.

On turn 34 the kernel selects task `0x23975000`, handle 175, at priority 127. Turn 35 resumes partition 20 at `0x10070`. The task uses the parent's reference to `iLOEvents` on handle 58. Operation 152 queues at depth one with peer field 127 and task state 21. The next task is `pwrmgr_measure`. The API task has no further observed dispatch here.

The observer examines the 1,024 simulated service directory records at each recorded task entry. All 48 samples lack the exact null-terminated `pwrmgr_api` key. These snapshots cannot exclude a registration and removal between samples. The last modeled time is 557529197886 Q32 ticks, leaving 22.986 simulated ms until the pending fan retry. No lookup result for that retry or first PWM time follows from this trial.

## Model boundary

The trial extends previously observed reply, queue, task and namespace checks to the power workers. It admits the third task reference via `TM_SVC` and the power-capping client's existing beacon lookup. The measurement worker uses the kernel's shared DRAM alias for two `MRSHMW` pages. Both first accesses are zero stores at `0x1782b98`. The physical pages are `0x67fe3000` and `0x67fe4000`. Page descriptors and backing ranges are checked. Physical shared-memory contents remain unverified.

The last completed turn delivers 4,164 bytes to the modeled BLACKBOX path. At the following receive mapping, the group-capping task has paired its request on handle 236 with the beacon worker. The trial checks the two request links, then stops before completing that transfer. No beacon response or power service registration is supplied.

## Reproduction

Run with the [stock replay prerequisites](health-retry-clock.md) at the archive root.

```sh
python3 -B offline/check_power_api_trial.py
bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-api
bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --trial-power-monitor
```

At the [trial prompt](worker-trials.md) enter `run` for an unchanged control. In another terminal set `trial_dir` to the printed temporary directory and apply the observer there.

```sh
patch --fuzz=0 -d "${trial_dir:?set the printed trial directory}" -p1 < evidence/lifecycle/power-api-trial.diff
```

Enter `run` again. Both children exit nonzero at unmodeled boundaries. The control stops after 18 completed turns on the earlier reply-priority check. The experiment ends with `POWER_API_PENDING` and an unmapped receive. While the parent is open, compare the second log against the [archived metadata](power-api-trial.ndjson.gz) and reverse the observer.

```sh
python3 -B offline/check_power_api_trial.py "$trial_dir/trial-2.log"
patch --fuzz=0 -R -d "$trial_dir" -p1 < evidence/lifecycle/power-api-trial.diff
```

Repeat the control with `run`, compare its log with the first and enter `quit`. Both unchanged controls matched byte for byte here. Reapplying the observer reproduced the same exploratory log. The [checker](../../offline/check_power_api_trial.py) rejected six altered traces. The trial includes no external network or hardware access.
