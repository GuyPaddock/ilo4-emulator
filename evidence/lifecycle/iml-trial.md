# HEALTH parent suspension and log delivery during the fan wait

**Exploratory application replay.** From the [fan sleep checkpoint](health-queue-trial.md) the [observer](iml-trial.diff) reproduces all 452 prior events, then follows another 314 scheduler turns. The zero and high cases end on turn 335 at the same native switch. The original fan task remains asleep. This is a continuation of the cold state in a forked process. The only new input varied between children is the byte returned by the modeled GPIO read.

## What ran

| Turns since fork | Observed execution |
| --- | --- |
| 22–25 | HEALTH activates Health - IML monitor at priority 128. It resolves the three producer objects 237, 238 and 242 through references 644–646. View 647 maps the producer's physical page 0x2409b000. |
| 26–33 | OCBB starts a one-second timer. The HEALTH parent activates tempSensorThresSrvcThread and suspends itself on operation 98, handle 4. The kernel selects that child. |
| 34–39 | The child creates tempSensorThresMonThread. Reference 693 takes the last slot on one page. References 694–696 occupy the first three slots on the next page. The service clears 519 words, registers its queue and publishes USERDEF_TEMP_THRES_ALERT on handle 708. |
| 40–116 | The clock advances while HEALTH clients exchange iLOEvents messages. Existing client checks verify the health_power send on handle 712. |
| 117–145 | The partition 45 caller exchanges 268 bytes in each direction with iLOService. Worker 1 serves the request paired to receive 68. LIBSYSINFO_SRV clears 647 words and registers its queue. Two priority 128 tasks start. The second TM_SVC task reference grows the receiver's table from 428 to 429. |
| 192–200 | The health_led client resolves HEALTH at handle 219. Two 1,092-byte requests and 1,100-byte replies use the previously published endpoint. Each exchange contains a nested GPIO read at offset 56. |
| 201–335 | Other workers run. The final timer witness verifies the original handle, record, wait node, task state and unchanged deadline when the scheduler selects the partition 1 engine. |

The [isolated ARM test](../../offline/check_iml_monitor.py) checks both constructor branches, the cached and uncached queue paths, an invalid index and a null destination. It supplies no successful lookup. In the scheduled run the initial page hash matches the [second producer publication](second-log.md). The five observed queue writes occur at offsets 32, 4, 56, 4 and 60. At both native copy returns the 512 bytes at stack address 0x200cb0 equal the corresponding source snapshot from offsets 72 and 584. The monitor waits on the ready semaphore after the second record. These checks establish delivery, without interpreting the records as sensor readings.

## Input assumptions and time

Partition 45 reads the existing simulated board halfword 4 at physical 0xc000000c. Its shared FYI status read at offset 32 matches svcsILO. Neither observation measures hardware. The [zero case](iml-trial.ndjson.gz) and [255 case](iml-high.ndjson.gz) supply the GPIO byte at 0xd1000038 only for the nested HEALTH request. The observer checks the command, caller, width, instruction, paired records and returned byte. No hardware meaning is assigned to the byte.

The [comparison](../../offline/check_iml_trial.py) accounts for all differences in the retained metadata. At turns 194 and 199 the sample and returned byte differ. At turns 195 and 200 the high case additionally maps shared FYI data, first reading offsets 4 and 1376 respectively. Page counts change and one operation 88 result register differs. Scheduling and the fan timer agree through the endpoint. Payloads are omitted, so identical reply contents or subsequent thermal decisions cannot be inferred.

Timer 407 was armed at 557628016494 Q32 ticks and remains due at 566217951086. After 216 idle deliveries the kernel clock reads 558461334638. That is **194.022 simulated ms elapsed and 1,805.978 ms remaining**. The model supplies clock samples. This does not predict physical latency. Startup has not demonstrated populated fan input ranges, a subsequent fan pass or PWM output.

## What another fan pass could establish

The [isolated count test](../../offline/check_fan_output_count.py) exercises the stock decision at `0x391bc` through the release site at `0x3942c`. It loads the worker's state pointers but skips startup, semaphore acquisition and reload checks. It supplies a zero request byte, synthetic records, a zero-backed summary page and a private register bank. The [earlier reload](health-reload.md) left the halfword at platform offset `0x1f50` zero. The native load at `0x9e05c` reads this field as the output loop count. The [two earlier ranges](fan-startup.md) at `0x1f48` and `0x1f4c` stay empty in all six controls.

| Synthetic mode | Count 0 | Count 1 | Count 6 |
| --- | --- | --- | --- |
| 1 | No channel store | One store of 87 | Six stores of 87 through 92 in order |
| 3 | No channel store | One store of zero | Six stores of zero |

Only mode 1 in these controls entered all three monitored thermal routines. Both modes reached `0x33fdc`. At count zero the preliminary helper still accessed the summary page, but the loop at `0x34a2c` skipped every channel. The probe checks entry into each channel, the dispatcher and the byte store at `0x20d90`, including target, value, order, cache and untouched channels. All six records are present even in the zero-count controls. Their group bytes are synthetic markers and have no thermal interpretation.

The [zero power sample](fan-power-trial.md) led to mode 3 at release. No evidence yet establishes the mode or record contents at the next scheduled decision. A wake, entry into the output routine, a register store and a temperature-driven command are four distinct observations. For the cold run, trace the actual mode and the producer of the count and record offsets before interpreting an output. Never insert these synthetic records into startup.

## Next dependency

A disposable continuation showed that the engine clock observer consulted an earlier DVC trace instead of the preceding scheduler switch. Using the latest switch in that experiment exposed board reads at offsets 0x408 and 0x40c of physical page 0xc0000000. Supplying the simulator's existing words led to a store at local 0x6db68 in MRDVCBUF. That offset is 2,920 bytes into the page. If the new fill is again 1,460 bytes it spans a second page. The length and backing must be verified before admitting that access. The earlier PECI accesses at the same offsets refer to a different physical page. The recording stops before the engine resumes and makes no claim about these exploratory inputs.

## Reproduce

Use a clean extraction of the post-publication bundle. For archive-only verification run `python3 -B offline/check_iml_trial.py`. For the isolated count test alone, use a fresh source directory inside that extraction and a Unicorn-enabled Python.

```sh
mkdir source
tar xf reference-source.tar.gz -C source
PYTHONPATH="$PWD/source/offline/qualification:$PWD/source/offline/recovery:$PWD/source/offline:$PWD/offline" \
  "$REPLAY_PYTHON" -B offline/check_fan_output_count.py /path/to/firmware.bin
```

For fresh scheduled trials follow the [service instructions](health-queue-trial.md) through the first successful child. Keep the prompt open and use the same trial directory and Python environment.

```sh
patch --fuzz=0 -d "$trial_dir" -p1 < evidence/lifecycle/iml-trial.diff
"$REPLAY_PYTHON" -B offline/check_iml_monitor.py /path/to/firmware.bin
```

Enter `run` for the zero case. After exit zero apply the [single-input change](iml-high.diff).

```sh
patch --fuzz=0 -d "$trial_dir" -p1 < evidence/lifecycle/iml-high.diff
```

Enter `run` again. Check exit zero. Use the printed log numbers for the two new children.

```sh
python3 -B offline/check_iml_trial.py "$trial_dir/trial-2.log" "$trial_dir/trial-3.log"
patch --fuzz=0 -R -d "$trial_dir" -p1 < evidence/lifecycle/iml-high.diff
```

Enter `quit` to discard the temporary tree. The diffs apply to the offline emulator only.
