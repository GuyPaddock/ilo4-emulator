# Power manager wake and child selection

The [SNMP continuation](snmp-log.md) leaves the fan retry 32 simulated ms away and the power manager wake 130.988 ms away. The fan therefore retries **before** this power initialization finishes. The last event here selects the second power child. HEALTH still needs `pwrmgr_api` and has yet to issue its first PWM command in continuous startup.

## What runs

The [observer](power-wake.diff) and [helper](../../offline/power_wake.py) follow 252 dispatches. Task `0x25753000` sends filesystem commands 8, 13, 13, 4 and 9. The second command 13 transfers 1,461 bytes across two destination pages, split 1,312 and 149. The replay checks both parts. The peer waits on semaphore 169 and simulated time advances through 150 idle deliveries.

| Event | Simulated Q32 time | Evidence |
| --- | ---: | --- |
| Fan timer 407 wakes | 557091051093 | Both HEALTH callers receive 138 for `pwrmgr_api`. The fan rearms for 125 ms until 557627922005. |
| Partition 20 timer 47 wakes | 557516300100 | The [500 ms wait](power-delay.md) ends. Execution reaches `0x1d590` and `0x3eb04`. |
| Same timer wakes again | 557520599363 | The first eight bytes of the new delay packet encode zero seconds and 4,294,967 fractional ticks, about 1 ms. The next fan retry is 24.988 simulated ms away. |

The clock model determines delivery times. The [deadline checker](../../offline/check_fan_deadline.py) verifies the first delivery crossing each deadline and the corresponding scheduled task. The remaining time predicts only the retry.

The selector returns zero at `0x3eb08`. The subsequent branch matches the earlier isolated case with a nonzero guard and both tested bits clear. No isolated guard or table fixture is installed here. The power manager sends `iLOService` command 11 with 268 bytes. R0 is zero at `0x5f9b8` and 13 at `0x3eb8c`. The meaning of 13 remains open. Two later `hostService` exchanges each copy 4,360 bytes out and 4,364 back. Seven BLACKBOX deliveries and the return at `0x10630` occur between those exchanges. The earlier host checkpoint now emits once so later calls retain their own attribution.

The kernel selects two children at priority 190 in the parent's namespace. Handle 138 starts `pwrmgr_host_transition_task` at `0x20e50`. It waits on semaphore 122 and the parent resumes. Handle 154 selects `pwrmgr_host_power_shutdown_task` at `0x22bc4`. This is a startup task name. The checkpoint ends before that child executes. There is no observed shutdown or service publication here.

## Controlled board inputs

The replay models the board, filesystem and clock. It executes stock guest instructions for the calls and byte operations. The GPIO worker receives three 12-byte requests and sends three 515-byte replies.

| Command | Byte offset | Observed operation |
| --- | ---: | --- |
| `0xde1` | 6 | Read and store the byte OR 32 |
| `0xde1` | 16 | Read and store the byte OR 1 |
| `0xce1` | 25 | Read only |

The [zero](power-wake.ndjson.gz) and [255](power-wake-high.ndjson.gz) cases differ at exactly five of 1,986 recorded events. Only the samples for these three reads and two stores change. The recordings omit payloads. They establish the same observed scheduling and calls under two synthetic inputs. Real board values, electrical effects, unlogged memory and later behavior remain unknown.

## Reproduction

From the [replay archive](health-retry-clock.md), run each case independently with the stock reference. The [checker](../../offline/check_power_wake.py) also works on the archived metadata alone. It rejects eleven single-field changes per case.

```sh
export REPLAY_PYTHON=/absolute/path/to/python
bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-wake
bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-wake-high
python3 -B offline/check_snmp_log.py
python3 -B offline/check_power_wake.py
python3 -B offline/check_fan_deadline.py
```

The [isolated GPIO test](../../offline/check_power_board.py) executes each observed access with every possible starting byte, including reply and store checks. These 768 cases cover only short ARM sequences. Run from the extracted archive in a subshell.

```sh
(
    set -eu
    ref=$(mktemp -d)
    trap 'rm -rf -- "$ref"' EXIT
    tar xf reference-source.tar.gz -C "$ref"
    PYTHONPATH="$ref/offline/qualification:$ref/offline/recovery" \
        "$REPLAY_PYTHON" -B offline/check_power_board.py /path/to/firmware.bin
)
```

Use [worker trials](worker-trials.md) to explore the selected child after matching the zero case. Repeat the cold replay for independent evidence.

## Cold checks and the next dependency

Both independent cold runs from clean extractions matched the preceding SNMP recording and the corresponding 1,986 power events. The working trial parent matched the network, SNMP and zero power recordings before any edits. Its first unchanged child stopped after 0.90 seconds at the shutdown child's 268-byte service transfer.

The optional [power monitor trial](power-monitor-trial.diff) continues in a fork. The child uses handle 160 with the messaging provider. The parent resolves `TM_SVC`. The fault monitor waits three simulated seconds on timer 162 while the state monitor sends an `iLOEvents` request on handle 58. Its first descriptor is 129 with length 40, so the existing short-event decoder applies. Length alone cannot identify the message type.

At `0x1dd68` the state monitor writes `0x400303` to the same modeled board word at `0x80200070` that supplied the earlier selector. The trial records the store and assumes **no side effects**. This is the first unqualified board assumption in this continuation. The monitor then yields, the queue handler waits and the parent sends a reference to task handle 118 via `TM_SVC` handle 161. The provider namespace has no free slot at total 415. The existing growth check follows the transfer. On resumption the monitor attempts a second store of the same value at `0x1ddd0` to `0x80200074`. The trial stops there before accepting it.

To reproduce this exploratory stop, start `--trial-power-wake` and enter `run` once. In another shell at the archive root set `trial_dir` to the printed disposable directory and run

```sh
patch --fuzz=0 -d "${trial_dir:?set the printed trial directory}" -p1 < evidence/lifecycle/power-monitor-trial.diff
```

Enter `run` again. Expect eight completed turns and `POWER_TRIAL pending store 0x80200074 0x400303` before a nonzero child exit. Reverse the observer with the same command plus `-R`, repeat the control and enter `quit`. The two controls matched byte for byte here. Reapplying the observer also reproduced the same exploratory log. All changes affect disposable Python files only.

The pair of stores warrants a shared register model. Their effect on later reads, interrupts or task readiness is unknown. The child results cannot establish service availability or a time to PWM.

The [scheduled monitor continuation](power-monitor.md) now models both stores and follows the device wait. The original fork still stops before the second store.
