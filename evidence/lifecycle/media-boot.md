# Embedded-media startup after PERSTAT

The [PERSTAT zero run](perstat.md) ends at an idle clock delivery for logger handle 325. Both continuations then follow the same four scheduled turns. Partition 6 runs twice, partition 25 once, then partition 7 resumes task `0x227d6000`. The stock code reaches local PC `0x14e08` with its scheduled stack. The traces agree through that entry.

## What the two samples establish

The [observer](../../offline/media_boot.py) checks the guest task, the page descriptor and the access width. At PC `0x14e20` the halfword load from local `0x1f00074` maps to physical `0x80000074`. The emulator supplies a synthetic sample. The firmware makes the branch decision.

| Sample | Native execution | Boundary |
| --- | --- | --- |
| [Bit 8 clear](media-boot-clear.ndjson.gz) | The call at `0x14e68` reaches operation 79 on handle 120 with arguments `0x1f14035` and `0xff01`. The kernel returns status zero. The caller later passes 100 at `0x14e70`. | Timer 57 blocks with 429,496,729 Q32 units remaining, approximately 100 ms. The next idle clock delivery precedes its deadline. |
| [Bit 8 set](media-boot-set.ndjson.gz) | The byte at `0x78d48` is one and the stack points to the AC-loss message at `0x14fdc`. Execution returns from the call at `0x14e54` and reaches `0x2dc74` and `0x2dca8`. | The observer stops before the byte load at `0x1be30` from local `0x1f10304`, mapped to `0xc0000304`. No value or reset outcome is supplied. |

The clear branch needs one more modeled input. The diagnostic load at `0x2eeb0` reads a synthetic zero byte at `0xd1000035`. The kernel status for operation 79 does not establish a physical register value. The model rejects other board reads and writes on that page. The timer trace ends before the minimal self-test message. A return from the AC-loss logging call on the set branch does not prove persistent logging or a completed device reset.

The observations favor a power-loss indication used by embedded media. They do not establish what sets or clears it, whether the host shut down cleanly or which automatic power-on setting was selected. Neither sample is a measured platform value. Neither branch establishes power-manager acquisition or PWM dispatch.

## Reproduction

Run from the checkout or extracted post-publication bundle using the [runner prerequisites](health-retry-clock.md).

```sh
python3 -B offline/check_media_boot.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-media
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-media-set
```

The first command checks the two recordings with the standard library. Each full run applies the [ordered emulator extension](media-boot.diff) in scratch space and compares the selected execution to its recording. The other branch remains an archived control. The [checker](../../offline/check_media_boot.py) verifies branch-specific call order, register arguments, timer state and the pending device address. It rejects six mutations for clear and five for set.

Two clean extractions independently reproduced the 338-event clear branch and the 335-event set branch. Both passed the preceding startup checks, including the 2,059-event zero PERSTAT stream.

## Exploratory continuation

Beyond the clear checkpoint a separate temporary run observed a queued host `iLOEvents` request, then a synchronous `LogService` lookup and a 280-byte transfer between tasks in partition 25. The existing cross-partition checker needs a narrowly scoped same-partition case here. A later visit to `lcq_health` at physical `0x2409b000` began with the exact page digest from the [earlier publication](smif-start.md). The stock writer used the next 512-byte slot starting at offset 584. Future checks should verify the second record and the full page across the two store stages before continuing. These observations relied on temporary observers and are outside both archived runs.
