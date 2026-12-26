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
3. The kernel eventually resumes HEALTH at `0x1780a28` with R0 zero. HEALTH reuses its buffer and sends `e10301010000000000000000`. A receive is now posted, so the kernel copies the packet immediately. HEALTH blocks for the reply and the scheduler selects BLACKBOX. This is the three-input comparison endpoint. The second packet has been delivered but has yet to execute in GPIO's dispatcher.

The second packet is identical across the three sample values. The traces establish this particular control-flow result. They do not exclude later effects on platform configuration or thermal behavior. Continuous startup has yet to reach the fan constructor.

## Reproduction and scope

Use the [standard stock replay environment](health-retry-clock.md). The longer command includes both earlier branches and may take several minutes. The firmware stays separate from the archive. The differences apply only to temporary Python emulator sources. Linux process forks preserve a shared initial state for each comparison.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-index
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-reply
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-peer
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-second
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-scan
python3 -B offline/check_gpio_index_trace.py
python3 -B offline/check_gpio_reply_trace.py
```

The last two commands check the archived evidence without Unicorn. The first rejects 15 mutations of the two retry branches. The second rejects 13 mutations of the deliveries, byte read, checked reply and subsequent switch.

## Peer registration

The [37-event continuation](gpio-peer.ndjson.gz) follows only the zero-byte branch after HEALTH blocks. Two BLACKBOX tasks run. One queues another GPIO request and the other blocks before the kernel selects partition 49's `pmci_service_task`.

Treating handle 258 as a direct region left the emulator unable to service the first store. The native slot holds a reference to a different object. The replay follows the same checked reference path used by the log worker. It verifies ownership, the initially empty translation, reciprocal binding and the full coarse table. The native mapping binds source handle 145 to local page `0x6b000`. The ARM store at `0x1782b98` writes four words starting at offset 16. The existing observer checks writeback and both copies of the page against its prediction.

The task submits `pmci_service_queue` with handles 145, 146 and 147. The registration returns zero and the scheduler selects `pmci_device_task`. This checkpoint ends before the device task starts. This is an exploratory schedule with synthetic inputs. It does not establish PMCI as a logical dependency of HEALTH or prove physical timing.

Run `python3 -B offline/check_gpio_peer_trace.py` for the saved trace and 18 negative controls. The cold replay also checks the three earlier reply branches.

## Second HEALTH reply

The [79-event continuation](gpio-second.ndjson.gz) starts at the PMCI selection. It retains the synthetic zero from the first HEALTH read. Stock instructions in `pmci_device_task` use the shared `iLOEvents` reference on handle 100. The sender descriptor is type 129 with length 40 and zero consumed bytes. The earlier observer expected type 1. The existing single-descriptor observer verifies the paired records, cursor movements, unchanged source page and predicted destination page.

The device task blocks on handle 151 and `pmci_device_poll` waits on handle 155. Their references resolve to opposite ends of the same pair. The replay checks the pending send's untagged queue head and tagged backlink separately. Statuses 202 and 225 occur on earlier calls and are retained without assigning error meanings. The PMCI parent suspends itself and the native scheduler selects GPIO.

The emulator supplies `0x5a` at physical byte `0x80000041` to distinguish the copied value from an unchanged zero. GPIO reads it at PC `0x100f4`. The native 515-byte reply places the sample at offset 1 and advances the descriptor cursor by 16. The observer verifies the HEALTH page and the return of its original request record. Operation 66 returns zero. HEALTH is runnable with state zero while GPIO remains current. No HEALTH instruction after this reply has been observed at this checkpoint.

Run `python3 -B offline/check_gpio_second_trace.py` for the archive and 17 negative controls. The synthetic values do not identify physical register contents or establish a thermal effect.

## HEALTH resumes and activates the PECI monitor

The [scan trace](gpio-scan.ndjson.gz) starts with GPIO still running. BLACKBOX reuses its pending record for a different 12-byte request. It asks for **two** indexed samples at `0x800000b8`. GPIO clears the index at PC `0x10a68`, reads two synthetic tags and replies. The VRD comparison still requires 128 samples on its indexed branch.

Stock HEALTH resumes at `0x1780a28` and reads the second sample, `0x5a`, at `0x84800`. Six more direct requests follow. Each includes a 12-byte packet and a 515-byte reply. The observer checks both task identities, the paired request records, the reply page, and the caller's byte load before admitting the next request.

| Request index | Physical byte address | Emulator input |
| --- | --- | --- |
| 0 | `0x80000040` | Zero branch of the earlier three-way comparison |
| 1 | `0x80000041` | `0x5a` from the preceding checkpoint |
| 2–3 | `0x80000042–43` | Zero |
| 4–7 | `0x80000060–63` | Zero |

The firmware chooses the addresses. The [observer](../../offline/gpio_scan.py) checks those addresses against the exploratory run and supplies the bytes. Their physical values and significance for platform selection are unknown. The trace proves neither that GPIO values cause task creation nor that they indicate fan presence.

HEALTH prepares `PECI SMBIOS update monitor` in state 4 with handle 152 and entry `0x2e4dc`. The address-space handler receives four references and replies. Operation 54 succeeds, leaving the child in state 0 at priority 127 while its parent still runs. This endpoint precedes child execution, fan construction and PWM dispatch.

Run `python3 -B offline/check_gpio_scan_trace.py` for the 549 archived events, including 28 switches and their matching resumes. The checker rejects 18 altered copies. Earlier checkpoints remain selectable.
