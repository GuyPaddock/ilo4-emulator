# GPIO retry and the first HEALTH reply

## The indexed read gates the queue

The [queue replay](gpio-queue.md) locates the two separate waits. The [new comparison](gpio-index.ndjson) runs from the next native dispatch of partition 14 at counter 43,106,550. It retains the intervening peer execution, including the repeated busy-device polls. The Python harness increases its dispatch budget and forks after the kernel selects GPIO. Both branches start with the same live request pair, saved context, queue head and HEALTH pages. No timer is manually expired and no task is selected by the experiment.

| Input at physical `0x800000b8` | Stock execution after the index clear at `0x10a9c` |
| --- | --- |
| All halfwords zero | Two reads at `0x10a78`, then timer 47 with 214748364 Q32 ticks remaining, about 50 simulated milliseconds. VRD remains paired and five callers wait. |
| Successive halfwords `i << 8` for `i = 0..127` | All 128 indices match. Operation 106 selects the reply descriptor. Operation 66 copies 515 bytes to VRD. Operation 59 receives the pending 12-byte request from partition 20. |

The high byte is a synthetic sequence counter. The emulator checks the firmware's R7 against the next sample number before returning the halfword. The low byte stays zero. These inputs are useful for identifying a dependency. They do not establish the actual register contents on the server.

The priority-190 `brownout` task submitted `e10b00370100000000000000`. The GPIO dispatcher issues a one-byte store of 1 at simulated physical address `0xd1000037`. The emulator records and discards this store. The kernel returns 515 bytes to the caller and selects it. No electrical effect, brownout event or change in power state is inferred from the task name or the store. At this boundary four requests remain queued, including HEALTH's. The [comparison observer](../../offline/gpio_index.py) rechecks the client tree and HEALTH pages before continuing.

## HEALTH's byte read

A [further continuation](gpio-reply.ndjson.gz) branches from this point three times. The [observer](../../offline/gpio_reply.py) checks the client identities and service payloads against the original pending records. Every branch executes the same 193 recorded events except for the synthetic input and observed sample in the reply.

1. The brownout task requeues twice using the same request record before blocking. GPIO handles those two calls, then partition 49, HEALTH, BLACKBOX and partition 25. The idle task's separate board operation uses the existing model for offset 4.
2. HEALTH's `e10301000000000000000000` causes a byte read at `0x80000040`, PC `0x100f4`. The three inputs are `0xa5`, `0xff` and zero. The entire saved HEALTH page is checked before the read and after the kernel reply. The emulator predicts the completed length of 515 at descriptor offset 44 and the sample at reply offset 1. The native copy supplies those bytes. A zero input alone would leave the pre-zeroed sample indistinguishable from an untouched byte.
3. The kernel eventually resumes HEALTH at `0x1780a28` with R0 zero. HEALTH reuses its buffer and sends `e10301010000000000000000`. A receive is now posted, so the kernel copies the packet immediately. HEALTH blocks for the reply and the scheduler selects BLACKBOX. This is the endpoint. The second packet has been delivered but has yet to execute in GPIO's dispatcher.

The second packet is identical across the three sample values. The traces establish this particular control-flow result. They do not exclude later effects on platform configuration or thermal behavior. Continuous startup has yet to reach the fan constructor.

## Reproduction and scope

Use the [standard stock replay environment](health-retry-clock.md). The longer command includes both earlier branches and may take several minutes. The firmware stays separate from the archive. The differences apply only to temporary Python emulator sources. Linux process forks preserve a shared initial state for each comparison.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-index
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-reply
python3 -B offline/check_gpio_index_trace.py
python3 -B offline/check_gpio_reply_trace.py
```

The last two commands check the archived evidence without Unicorn. The first rejects 15 mutations of the two retry branches. The second rejects 13 mutations of the deliveries, byte read, checked reply and subsequent switch.

The reply continuation was tested from saved process state in the offline development harness. Its additional service calls remain exploratory. The next dependency is scheduling the service again for the second request, including peer queue registrations that run before its next dispatch. No physical timing, board state, boot safety or fan policy is qualified here.
