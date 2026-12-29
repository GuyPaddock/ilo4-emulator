# Engine resume during the fan wait

The [zero GPIO case](iml-trial.md) now continues for another 272 scheduler turns. The [recording](engine-resume-trial.ndjson.gz) contains 1,923 metadata events after the original 5,900. HEALTH's fan task remains asleep. The scheduler selects SNMP_CLIENT_THRD at turn 607. Its next transfer is outside this recording.

## What changed

| Turns after the fan sleep | Evidence from the scheduled child |
| --- | --- |
| 336–341 | The partition 1 engine runs under prefix 0x1e000000, fills descriptor slot 2, exchanges 2,112 bytes each way with dlbuf and finishes arming timer 208 across a preemption. |
| 348–369 | CHIF transfers its task reference to TM_SVC. AMS Listener passes an endpoint to iLOEvents, sends 4,112 bytes and receives 2,652. The observer checks both copy directions against separate source and destination page boundaries. |
| 394 | CHIF maps a platform view. Three pages coincide with the earlier HEALTH view, including the page holding the channel count. |
| 431 | The HEALTH CPU worker sleeps for one second. |
| 459–516 | A partition 25 client uses hostService handle 432 for commands 9, 10 and 11. Each exchange transfers 4,360 bytes out and 4,364 back. Nested service calls reuse the same simulated ASM storage. |
| 590–607 | CHIF resumes and delivers two notices. The scheduler selects the next client. |

The [observer](engine-resume-trial.diff) checks the immediately preceding scheduler switch in the checkpoint child. The older DVC trace describes an earlier engine dispatch. The current prefix must match the kernel word and the processor register. The [engine model](../../offline/engine_resume.py) checks the existing namespace binding and all 16 page descriptors before mapping the first two pages. The first retains the three previous fills. The second starts with a synthetic sentinel. Stock code loads the slot's destination at 0x13f64 and enters the clear at 0x1782b4c with length 1,460. Starting at byte 2,920, the clear reaches 284 bytes into the next page. The model checks 365 word stores, three byte stores and three reads, and compares both complete pages. The service copy then writes 528 words in spans of 1,164 and 948 bytes.

The board model provides six zero words at offsets 0x408, 0x40c and twice at 0x88 and 0x8c on physical page 0xc0000000. GPIO and host register stores marked discarded have no modeled device effect. The host exchanges run inside the emulator. The log retains transfer metadata without payloads. This is exploratory continuation with simulated hardware, time and service dependencies.

## What this says about the fan

Twelve observations verify timer 407, its owner and wait link. At each observation physical page 0x2295c000 contains one nonzero byte at offset 0xf40. The two input ranges, output start and channel count are all zero. These are samples. They cannot exclude writes between observations. The earlier [index experiment](fan-index.md) used reconstructed records in a separate machine. No such records were injected here.

The clock advances through two runnable samples and 140 idle deliveries from 558461334638 to 559024022599 Q32 ticks. The deadline remains 566217951086. That gives **325.033 simulated ms elapsed and 1,674.967 ms remaining** from the original two-second arm. No fan resumption or PWM dispatch occurs in this interval. The next dependency is the newly selected client's endpoint transfer. Continue observing the producer of the platform records independently of the clock.

## Reproduce

Run `python3 -B offline/check_engine_trial.py` for archived checks. The [checker](../../offline/check_engine_trial.py) links the prior buffer and timer, checks the transfers and fan samples and rejects six altered traces.

For fresh execution use the post-publication bundle and follow the [IML procedure](iml-trial.md#reproduce) through reversing the high GPIO input. Keep the prompt open. Apply these changes only to the disposable emulator tree.

```sh
patch --fuzz=0 -d "$trial_dir" -p1 < evidence/lifecycle/engine-resume-trial.diff
cp offline/engine_resume.py "$trial_dir/offline/qualification/"
PYTHONPATH="$trial_dir/offline/qualification:$trial_dir/offline/recovery:$PWD/offline" \
  "$REPLAY_PYTHON" -P -B offline/check_engine_resume.py /path/to/firmware.bin
```

The [isolated test](../../offline/check_engine_resume.py) supplies synthetic mappings and enters the packing and copy routines separately. It checks two sentinel values and five invalid bindings. Use Python 3.11 or later with `-P` so the assembled buffer module takes precedence.

Enter `run` at the checkpoint and require exit zero. Use the printed child number in `python3 -B offline/check_engine_trial.py "$trial_dir/trial-4.log"` to compare all 607 turns including both prior segments. Enter `quit` to remove the disposable tree.
