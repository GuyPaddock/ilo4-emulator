# USB diagnostic return and embedded-media wakeup

After the [monitor and service calls](task-monitor.md), the scheduler gives partition 25 task `0x240a9000` the CPU. The [continuation](media-resume.diff) follows five more turns through the next embedded-media device read. The [zero](media-resume.ndjson.gz) and [alternate](media-resume-alt.ndjson.gz) recordings each contain 35 events. The [checker](../../offline/check_media_resume.py) requires equality after normalizing only the first two device samples.

## Which inputs affect the USB diagnostic?

The [observer](../../offline/usb_diagnostic.py) validates the current task, ARM load sites, access widths and active page descriptors. It supplies synthetic values only for the following reads and rejects writes to either device page.

| PC | Local address | Page descriptor | Physical address | Zero | Alternate |
| --- | --- | --- | --- | --- | --- |
| `0x19524` | `0x1f13000` | `0xc0010ff2` | `0xc0010000` | 0 | 1 |
| `0x1952c` | `0x1f13014` | `0xc0010ff2` | `0xc0010014` | 0 | `0x80000000` |
| `0x45874` | `0x1f02070` | `0x80200ff2` | `0x80200070` | 0 | 0 |

The last read reuses the [existing selector](host-monitors.md). Both trials take the common branch. At `0x19944` the firmware writes `0x8000` back to `0x5c0b8` and changes `0x5c0bc` from `0x8100` to `0x8140`. Handle 119 receives operation 88 before control returns to `0x195f8` with the original SP, R5 and R6. The partition 25 worker then waits on handle 296 for approximately 100 simulated ms. These comparisons do not establish physical port status, read side effects or equality of all machine state.

## The delayed media path

The [earlier clear sample](media-boot.md) left media task `0x227d6000` waiting on timer 57 until 555733703988 Q32 ticks. No intervening checkpoint shows it running. After two additional idle deliveries for partition 6, the clock reaches 555733854313, about 35 simulated microseconds past the deadline. Partition 6 posts another wait and the kernel switches to the original media resume PC.

At `0x14e98` the existing observer checks the stack argument `0x15028`. The stock string there is “Performing minimal self test.” The call returns zero at `0x14e9c`. This establishes execution of the logging call. Persistent logging and a successful self-test remain unverified.

Both the earlier AC-loss branch and this delayed branch reach `0x1be30` with the same pending byte read from local `0x1f10304`, physical `0xc0000304`. The checkpoint stops before the load. It does not establish that both paths have identical global state. HEALTH timer 407 remains 283424891 Q32 ticks (65.990 simulated ms) away at the last clock delivery. No power-service publication or PWM dispatch has occurred.

## Isolated next step

The [media byte probe](../../offline/check_media_byte.py) supplies a synthetic stack, device pointer and register inputs at `0x1be30`. Across all 256 starting bytes, `0x1be40` stores the original byte with bit 2 cleared. A separate load at `0x1b9a4` polls the same address. For each starting byte the probe varies bit 1 of this second sample. With bit 1 clear the routine reaches its epilogue with R0 zero. With bit 1 set the probe stops before the call at `0x1b9c4`. These 512 cases execute stock code in isolation. The next continuous model needs an explicit second sample and must distinguish a discarded store from an actual hardware effect.

## Exploratory continuations beyond the checkpoint

Two temporary runs began with a synthetic byte of 4 and discarded the resulting byte store of zero. These runs are outside the packaged trace comparison.

- A follow-up sample of zero reached the existing board counter at offsets `0x98` and `0x9c`, then another byte read at PC `0x1b92c`. The physical response to the previous store remains unknown.
- A follow-up sample of 2 caused a new wait on timer 57 for 429496729 Q32 ticks. During that interval two clients in partitions 38 and 35 resolved `OEM_service`. With provisional observer extensions the first request paired directly and the second queued until the first reply. Both transferred 144 bytes out and 272 back. The next unmodeled write came from task `0x25093000` at PC `0x1782b98`, local `0x640c`. Establish page ownership and the expected initialization span before permitting that store in the model.

The two samples change which tasks run while HEALTH waits. Neither sample has hardware provenance. Keep the clear and waiting paths separate when extending the replay.

## Reproduction

Use the [cold replay](health-retry-clock.md) with `--through-media-resume` or `--through-media-resume-alt`. The two commands use the same media boot input and differ only in the USB samples. For archived checks, run

```sh
python3 -B offline/check_task_monitor.py
python3 -B offline/check_media_boot.py
python3 -B offline/check_media_resume.py
python3 -B offline/check_fan_deadline.py
```

For the isolated media check in a checkout, run

```sh
PYTHONPATH=offline/qualification:offline/recovery .replay-cache/venv/bin/python -B offline/check_media_byte.py .replay-cache/ilo4_277.bin
```

In a clean bundle extraction use the same [reference-source setup](task-monitor.md#reproduce) as for the USB diagnostic.
