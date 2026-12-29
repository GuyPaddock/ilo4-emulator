# HEALTH services during the fan wait

The exploratory cold run now reproduces the [fan power and sleep recordings](fan-power-trial.md) through nested activation. The [checkpoint observer](fan-sleep-checkpoint.diff) follows the scheduled zero-input case. It checks all 3,367 power events in 172 turns before allowing a fork. No earlier trial edits are needed. This is an application and kernel replay with modeled clocks and peripherals.

The [continuation](health-queue-trial.diff) adds [452 events](health-queue-trial.ndjson.gz) in 21 scheduler turns. It runs in a child of that checkpoint. The new observation code checks native mappings, task activation and directory links. It supplies no successful calls or wakeups. The child reloads the task observer explicitly because the parent already owns the live interface instance. The current Python caller remains on the parent's original code until it returns.

| Turn of publication | Service | Source and view handles | Local clear range, end excluded | Word stores | Directory slot and server handle |
| --- | --- | --- | --- | --- | --- |
| 2 | HEALTH | 534 and reference 257 | 0xf010–0xf830 | 520 | 243 and 538 |
| 11 | PECI | 574 and reference 258 | 0xbf01c–0xbf848 | 523 | 245 and 578 |
| 17 | platDefService | 600 and direct view 601 | 0x1fa04c–0x1fa8a8 | 535 | 247 and 605 |
| 21 | platDefChifService | No queue clear observed | — | — | 248 and 627 |

For each clear the [observer](../../offline/health_service_queue.py) binds the allocation to its owner and view before operation 21, checks the coarse table and reciprocal binding, follows every word store and compares both complete pages including guard bytes. The queue geometry is specific to these three calls. The [isolated ARM check](../../offline/check_health_queue_fill.py) separately exercises the HEALTH constructor and sizing instructions. A capacity of 2,095 returns 130. Both 2,096 and 4,096 admit the one-slot geometry. The isolated check skips allocation.

The parent starts peci_service, platDefService and platDefChifSvc at priority 133. peci_service activates peci_vc_mon at 127. At 565 objects, 53 inline and eight full leaves, the handler needs four more references. The next directory entry changes from zero to a distinct aligned page. The observer checks the preceding eight entries, the following empty entry, references 566–569 and the blank remainder of the new page. This checks the observed allocation, without generalizing to other table layouts.

Each directory observation checks reciprocal endpoint links at the service's operation 56 wait. Two monitor sends to iLOEvents are still outstanding here. The [IML continuation](iml-trial.md) follows the parent’s request to create Health - IML monitor. The recording stops before that exchange. Neither service publication nor the CHIF name establishes delivery of platform data, a live host interface or populated thermal ranges. The fan has not resumed from the two-second wait. The next target is its scheduled wake and the state of those ranges at that point. First PWM dispatch from startup remains open.

## Reproduce

Run from the extracted bundle root with the stock reference and Unicorn interpreter supplied separately. For archive checks alone run the first two commands.

```sh
python3 -B offline/check_fan_sleep_trial.py
python3 -B offline/check_health_queue_trial.py
export REPLAY_PYTHON=/path/to/python
bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --trial-fan-sleep
```

Leave the prompt open. In another shell at the same bundle root, set the interpreter and disposable directory to the actual paths.

```sh
export REPLAY_PYTHON=/path/to/python
trial_dir=/path/printed/by/runner
python3 -B offline/check_fan_sleep_trial.py "$trial_dir/cold.log"
patch --fuzz=0 -d "$trial_dir" -p1 < evidence/lifecycle/health-queue-trial.diff
cp offline/health_service_queue.py "$trial_dir/offline/qualification/"
export PYTHONPATH="$trial_dir/offline/qualification:$trial_dir/offline/recovery"
"$REPLAY_PYTHON" -B offline/check_health_queue_observer.py
"$REPLAY_PYTHON" -B offline/check_health_queue_fill.py /path/to/firmware.bin
```

Enter `run` at the prompt. Check the printed child exit status is zero and run `python3 -B offline/check_health_queue_trial.py "$trial_dir/trial-1.log"` using the actual child number. Enter `quit` to remove the temporary tree. See [worker trials](worker-trials.md) for limits and isolation.
