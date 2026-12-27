# Task monitor calls and three service round trips

The [service receive](service-post.md) remains linked when partition 25 runs TASK_MONITOR at `0x240b5000`, priority 190. The [next trace](task-monitor.ndjson.gz) spans 52 scheduler turns, 13 idle deliveries and 417 events. The [replay changes](task-monitor.diff) install a [call observer](../../offline/task_monitor.py) in the temporary emulator.

## Delivery and completion

At `0x200a38a8` the observer follows two descriptor visits with rows `(0, 1536, 0, 0)` and `(129, local + 40, 13, 0)`. The earlier three-row platform send with a 12-byte payload and 40-byte response cannot describe this call. The checks follow the linked send record through synchronous unpairing, compare full pages before and after delivery and check receiver readiness. The observer supplies no reply.

| Monitor handle | Receiver handle | Capacity in bytes | Bytes copied |
| --- | --- | --- | --- |
| 403 | 68 | 268 | 13 |
| 404 | 67 | 12 | 12 |
| 405 | 84 | 4 | 4 |
| 406 | 116 | 4620 | 13 |
| 407 | 122 | 16456 | 13 |
| 408 | 94 | 4116 | 13 |
| 409 | 152 | 4360 | 13 |

The declared length stays 13 even for short receives. The first call uses the queued iLOService sibling, 406 reaches the configuration endpoint and 407 reaches the newly published service. All seven receivers post again.

Instruction `0x1ed18` writes byte 5 to modeled address `0xc0000096`. The emulator records and discards the write. Its hardware effect is unknown. The monitor then waits on handle 78 for 21474836480 Q32 ticks, exactly five modeled seconds. This wait is independent of the proposed fan hold. Monitor handle 407 and HEALTH timer 407 belong to different namespaces.

## Client traffic

Partition 39 task `0x2518d000` uses handle 68 for three round trips to partition 19 receive 122. The shared transport observer checks individual store widths, offsets and values, whole destination pages and reversed record ownership. Each 16,456-byte request takes 4,114 word stores across spans of 328, 4096, 4096, 4096 and 3840 bytes. Each 1,880-byte reply takes 470. Seven BLACKBOX exchanges intervene before the first reply. The same receive must be posted again after each reply. No paths, message contents or payload digests are needed in the recording.

## Next dependency

At clock 555725260083, the fan deadline of 556017279204 is 292019121 Q32 ticks (67.991 simulated ms) away. The scheduler selects partition 25 task `0x240a9000`. There is still no publication of `pwrmgr_api` or initial PWM dispatch.

A separate exploratory continuation encountered a read at PC `0x19524`, local `0x1f13000`, physical `0xc0010000`. The MRC0010 mapping establishes the address. USB observations at other offsets do not establish a return value here. This read falls outside the archived comparison.

### Isolated USB diagnostic

The [isolated ARM probe](../../offline/check_usb_diagnostic.py) starts at `0x19510` with a synthetic stack. Sixteen cases exercise both zero and nonzero values for two device words and all four combinations of selector bits 24 and 25. Actual ARM loads read local `0x1f13000` and `0x1f13014` at PCs `0x19524` and `0x1952c`. The helper at `0x45864` reads local `0x1f02070` at `0x45874`.

| Selector bits 25 and 24 | Helper result | Path |
| --- | --- | --- |
| 00 or 10 | 0 | Common branch |
| 01 | 1 | Prepare “BMC USB port is not functional” only if both device words are zero |
| 11 | 0xffffffff | Common branch |

The stock code conditionally ORs both words only when the helper returns one. With the replay’s zero selector the words cannot change this decision. The extended probe compares the full ordered write trace through return, the 119-byte message field and adjacent sentinel, both flag stores, SP and the restored input registers R5 and R6. It establishes neither physical port status nor read side effects. The [next checkpoint](media-resume.md) checks both descriptors and compares the scheduled diagnostic with two sets of modeled inputs.

## Reproduce

Use the [cold replay](health-retry-clock.md) with `--through-task-monitor`. The [checker](../../offline/check_task_monitor.py) rejects 11 altered cases. To check the recordings alone, run

```sh
python3 -B offline/check_service_post.py
python3 -B offline/check_task_monitor.py
python3 -B offline/check_fan_deadline.py
```

For the isolated USB experiment in a checkout, run

```sh
PYTHONPATH=offline/qualification:offline/recovery .replay-cache/venv/bin/python -B offline/check_usb_diagnostic.py .replay-cache/ilo4_277.bin
```

In a clean extraction of the replay bundle, extract `reference-source.tar.gz` to a separate directory. Prefix both PYTHONPATH entries with that directory and use absolute paths to the interpreter and firmware.
