# Power API publication from cold startup and checkpoint

**Reproduced from cold startup with modeled inputs.** On turn 92 the simulated directory contains a unique exact `pwrmgr_api` entry in slot 241. Its endpoint links both ways to the power API task's local handle 255. This is the first observation of the link. No HEALTH lookup, service reply to HEALTH or PWM dispatch has been established here.

## Evidence and limits

The [launch checkpoint](power-api-trial.md) matched a separate cold run. The [registration observer](power-registration-trial.diff) runs only in a child of the monitor checkpoint. Two children reproduced the original 528 events and [344 more events](power-registration-trial.ndjson.gz) over 44 additional turns. The child reloads the Python transfer and timer helpers while preserving the existing receive class for pending objects. It does not advance the clock to favor the fan or insert a directory entry.

- Native copies pair the beacon and ROM requests of 108 and 20 bytes with replies of 340 and 280 bytes. The measurement worker's host request and reply span pages with 1,090 and 1,091 observed word stores. These transfers use modeled DRAM and the existing task and page checks.
- The API task obtains handles 226 and 227. The event receiver acquires the second as 420. The reply descriptor's second word is zero at `0x5f030` and remains zero in the caller at `0x5e220`. Execution passes through cleanup at `0x5e230` and reaches the constructor at `0x1881164`.
- In [ten isolated ARM cases](../../offline/check_power_api_event.py), synthetic transport results 0 and 58 each accompanied reply words 0, 1, 2, 0x80000000 and 0xffffffff. Every nonzero case requested operation 153 on the first handle. Zero selected cleanup. The tests stop at those boundaries and use a sentinel second handle. They establish the branch for these inputs only.
- The queue mapping uses region 251 and reference 257. Turn 91 returns a zero registration response for `pwrmgr_api_queue` with mutex 252 and semaphore 253. All 92 turn-entry samples lack the exact service name. Before the final clock delivery on turn 92, the observer resolves local object 255 to type 2 at `0x2398b240`. The directory record has tag 131 and points to type 2 at `0x26380a40`. The reciprocal peer pointers distinguish publication from queue creation.
- The parent rearms timer 47 for one second. Five clock deliveries move modeled time from 557529197886 to 557537800706 Q32 ticks. Fan timer 407 remains due at 557627922005, a difference of 20.983 simulated ms. This says nothing about physical latency or elapsed work to reach PWM.

The [synthetic board inputs](power-monitor.md), shared-memory assumptions and modeled clock still apply. The [next checkpoint trial](fan-power-trial.md) follows the measurement worker, both HEALTH requests and the fan release.

## Reproduce

Use the [stock prerequisites](health-retry-clock.md). Check the archived rows without firmware using the first command. For isolated tests extract the bundled source into a disposable directory and use the configured Unicorn interpreter.

```sh
python3 -B offline/check_power_registration.py
base=$(mktemp -d)
tar -xf reference-source.tar.gz -C "$base"
PYTHONPATH="$base/offline/qualification:$base/offline/recovery" "$REPLAY_PYTHON" -B offline/check_power_api_event.py /path/to/firmware.bin
bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --trial-power-monitor
```

After the prompt, in another terminal set `trial_dir` to the printed disposable directory. Apply the launch observer once, then the registration observer.

```sh
patch --fuzz=0 -d "${trial_dir:?}" -p1 < evidence/lifecycle/power-api-trial.diff
patch --fuzz=0 -d "$trial_dir" -p1 < evidence/lifecycle/power-registration-trial.diff
```

Enter `run`. Expect exit 0 after 92 turns. Before entering `quit`, compare the actual child log using its printed number.

```sh
python3 -B offline/check_power_registration.py "$trial_dir/trial-1.log"
```

The log comparison additionally checks the branch sites and returned handles. The archived rows alone do not contain those prints. Discard the extracted source after testing. The [independent observer](power-registration.diff) applies directly after the cold launch observer. Use `bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-registration` to reproduce all 92 turns without reloading or interactive hooks. The first cold attempt misclassified an earlier beacon reply on the same handle. The revised observer requires the power API phase and checks the receiving task on replies. The run matched the same 528 launch and 344 continuation events, including all observed API branch sites.
