# Repeat a worker trial from a single cold startup

Use this developer mode to investigate a failure after the [partition 44 network client](network-client.md). It needs Linux, a single-threaded Python interpreter and the usual stock reference and Unicorn installation.

```sh
export REPLAY_PYTHON="$PWD/.replay-cache/venv/bin/python"
"$REPLAY_PYTHON" -B offline/test_worker_trials.py
bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --trial-network-client
```

The runner prints the disposable directory. Wait for the prompt. The first startup still runs the stock firmware. The [trial hook](worker-trials.diff) checks the last timer wait and the [helper](../../offline/worker_trials.py) compares all 2,511 events from this checkpoint with the recording before enabling trials. The ordinary qualification command remains `--through-network-client`.

1. Enter `run` once as a control. Inspect `trial-1.log` in the printed directory. Each trial has a separate log. A nonzero child exit typically means an assertion or an unmodeled access. Inspect the stopping point before interpreting it.
2. For a short experiment, edit only the disposable Python observer in `offline/qualification/dispatched_startup.py` under that directory. Enter `run` again. Use the same control to test reproducibility. Leave the reference image unchanged.
3. Save any useful source changes separately before entering `quit`. The runner removes the entire temporary directory on exit. Keep raw logs private. The prompt also exits after 15 minutes without input or 100 prompts. Each child gets a 180-second alarm and at most 1,024 additional scheduler turns. The shell bounds the session to one hour.

## Branch after the SNMP log worker

Use `--trial-snmp-log` in place of `--trial-network-client` to continue from the [later checkpoint](snmp-log.md). The [second hook](snmp-trials.diff) requires both recordings to match before accepting input. Follow the same control procedure. The optional `trace_trial_turn` function in the disposable dispatch module is reloaded in each child. It can observe subsequent turns without editing the active scheduler frame. Use `--through-snmp-log` for independent verification. The identity experiment below applies only at the earlier checkpoint.

## Branch at power child selection

Use `--trial-power-wake` to start a trial at the [second power child](power-wake.md). The [hook](power-trials.diff) checks the network client, SNMP log and 1,986 power events before the prompt. This mode accepts only the three zero board samples. It rejects the alternate recording even though both cases select the same child. The reloadable observer and 1,024-turn limit apply here too. Use `--through-power-wake` for the ordinary cold comparison. See the [monitor experiment](power-wake.md#cold-checks-and-the-next-dependency) for a reversible trial after the prompt.

## Branch at the second power service worker

Use `--trial-power-monitor` for the [IODSES continuation](power-monitor.md). The [observer](monitor-trials.diff) requires all three earlier recordings and the 200 monitor events. The branch begins after worker 2 sends its filesystem request. Do not apply the earlier monitor experiment to this mode. Use `--through-power-monitor` for the independent comparison. The [power API trial](power-api-trial.md) applies only after this later prompt. Follow it with the [registration trial](power-registration.md) for the linked directory entry. The independent `--through-power-api` run stops at launch and `--through-power-registration` checks publication. The [fan power trials](fan-power-trial.md) continue the fork to the two-second wait and nested HEALTH activation.

Use `--trial-fan-sleep` to reproduce the zero case through nested activation from a cold start. The [service continuation](health-queue-trial.md) checks all eight recordings before the fork and applies its observer only in the disposable tree.
Extend the disposable service observer with the [IML trials](iml-trial.md) to compare both GPIO inputs through the next engine selection. After reversing the high GPIO case, use the [engine trial](engine-resume-trial.md) for the next 272 turns.

## What can change

The waiting process forks before the continuation. The child reloads the assembled Python dispatch module and returns to the active scheduling loop. Subsequent calls pick up changed worker functions such as `check_initial_partition`. The already executing outer Python frame keeps its original instructions. Imported dependencies stay loaded unless explicitly reloaded in the child. Start a new cold session for changes to the active loop, earlier initialization, mapping setup or timer history.

The fork preserves Python, Unicorn and simulated RAM state in process memory. It cannot undo file writes or isolate shared external resources. Keep trials offline with private, process-local memory. Never use this mode with live devices. The parent waits for each child and collects its status. There is no saved memory image, daemon, external network connection or automatic replay after exit.

## Evidence standard

These trials skip most independent preflight and post-run checks. Changes can affect the interpretation of state inherited from the parent. Their results are exploratory. Promote a change only after a fresh cold run through the same boundary with a matching trace and negative controls. Keep the [staged fan worker](../../health-lifecycle.md) separate when testing thermal behavior before continuous startup reaches PWM.

## Reproduce the worker identity check

Use two terminals in the project root. Start trial mode in the first and enter `run` once. Keep it open at the prompt. In the second, set `trial_dir` to the **printed disposable directory**. The following change applies only to the two assembled Python observers there.

```sh
patch --fuzz=0 -d "${trial_dir:?set the printed trial directory}" -p1 < evidence/lifecycle/worker-identity.diff
```

Enter `run` again in the first terminal. Look for `WORKER_LINKS_OK` in `trial-2.log`. The [identity experiment](worker-identity.diff) explicitly reloads the local service observer in the child. It checks the partition 29 request and the provider's selection of worker 1 while receive 68 is paired. It also admits the existing configuration open for that worker. It does not supply a service result.

Restore the disposable observers in the second terminal.

```sh
patch --fuzz=0 -R -d "${trial_dir:?set the printed trial directory}" -p1 < evidence/lifecycle/worker-identity.diff
```

Enter `run` a third time. Compare the two control logs with `cmp "$trial_dir/trial-1.log" "$trial_dir/trial-3.log"` before entering `quit`. All three children are expected to stop at unresolved checks. The control reaches the partition 29 mapping boundary. The identity experiment reaches the outer scheduler's provider file-worker assertion.

## Measured behavior

In a local session the initial startup took about 20 minutes. Seven trials after that startup took 0.98–1.23 seconds each, including child exit. These timings apply to the first few turns after this particular checkpoint. Replaying a longer suffix costs more. The unchanged control produced identical logs before the observer edits, after restoration and after reversing the saved diff. The parent exited and the runner removed the temporary directory.

Worker 1's local task slot was `0x240b9480`. It contained type 6, handle 136 and task `0x2408d000` in the provider namespace. The observed stack pointer 941608 was within the recorded bounds 925696–941764. The two linked requests `0x242ef300` and `0x240bb380` belonged to the partition 29 client and the provider. The [SNMP replay](snmp-log.md) now connects this worker to the earlier activation. Changing that already active frame requires another cold start.

The trial parent used an earlier observer that emitted one additional reference event in the USB recording. Its network client recording matched all 2,511 expected events. The bundled observer limits the extra observation to the new interval. The ordinary cold run checks the USB recording separately.
