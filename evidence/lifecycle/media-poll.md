# Two responses to the first media poll

The [scheduled wakeup](media-resume.md) stopped before a byte read. The [continuation](media-poll.diff) resumes that instruction within the same scheduled turn. Both trials keep the earlier boot-status bit clear and the USB samples zero. Only the second media sample changes. Neither value comes from physical hardware.

The [device model](../../offline/media_poll.py) checks task `0x227d6000`, the active page descriptor `0xc0000ff2`, access widths and the order of the loads and store. At `0x1be30` the byte read from physical `0xc0000304` receives 4. Stock instructions clear bit 2 and issue a byte store of zero at `0x1be40`. The emulator discards that store. The branch depends on the new sample at `0x1b9a4`.

| Independent sample | Scheduled result |
| --- | --- |
| [0, bit 1 clear](media-poll-clear.ndjson.gz) | The task reads both words of the modeled board counter at offsets `0x98` and `0x9c`. They give 69418571 and 0. Execution stops at `0x1b92c` before another byte read at the original address. |
| [2, bit 1 set](media-poll-wait.ndjson.gz) | Operation 70 succeeds on handle 57. The worker blocks on the earlier timer record with 429496729 Q32 ticks remaining, about 100 simulated ms. The next idle delivery occurs one counter tick later. |

The [discovery continuation](discovery.md) follows only the waiting branch. That branch allows other workers to run. No evidence here establishes an actual device latency, self-test result or preferred hardware sample.

## Reproduce

Use the [cold runner](health-retry-clock.md) with `--through-media-poll-clear` and `--through-media-poll-wait`. The [checker](../../offline/check_media_poll.py) links both six-event recordings to the same preceding device read and rejects seven altered cases per branch.

```sh
python3 -B offline/check_media_resume.py
python3 -B offline/check_media_poll.py
```
