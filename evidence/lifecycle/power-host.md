# Power manager resumes after hostService publication

The [IP-to-ROM checkpoint](ip-return.md) stopped at a configuration open. The next 99 scheduler turns reach a successful lookup of `GpioService` by power task `0x23990000`. This task is a client of two services here. Its own `pwrmgr_api` publication is still outstanding.

## File and event ownership

The [first 87 turns](power-host.ndjson.gz) contain 1,115 events. IP-to-ROM completes four open, read and close cycles. Each 18-byte read matches the digest of the earlier [configuration write](provider-config.md). Task `0x2407c000` touches offset `0x360` on the existing synthetic ASM SRAM page at local address `0x1000` and physical address `0xd0000000`. Its timer 393 blocks for ten simulated seconds while other tasks continue.

The [runner extension](power-host.diff) corrects two stale entries in the emulator's pending event records. The earlier local IP-to-ROM reply consumes a linked request. The [supplementary observation](oem-handoff.ndjson.gz) records the OEM worker's 40-byte transfer during the preceding checkpoint. The original 153 events remain separately comparable. Retire each pending entry only on observed completion. A later host child queues on handle 108 and receives value 22. Leaving the old entries in place falsely attributes outstanding work to the earlier clients.

The OEM exchange on handle 107 delivers 144 bytes and returns 272. The trace checks 36 and 68 payload stores, the linked wait and the child's clock samples. These samples reuse the modeled counter.

## Host message and reply

The same power task and descriptor that received 138 during [fan retry](fan-retry.ndjson.gz) now acquire handle 93. Six partitions resolve the same published endpoint at slot 211. The [message observer](../../offline/power_host.py) checks the local reference, reciprocal endpoint, request pair, descriptor cursors and distinct backing pages before accepting a transfer. It compares the complete affected pages and ordered ARM payload stores with the expected copy.

| Power task transaction | Bytes | Destination split | Word stores |
| --- | ---: | --- | ---: |
| Command 9 to task `0x23607000` | 4,360 | 828 + 3,532 | 1,090 |
| Reply to power task | 4,364 | 2,916 + 1,448 | 1,091 |

The [next 12 turns](host-replies.ndjson.gz) add 95 events. Five callers queue. The service handles commands 9, 28, 9, 9, 42 and 42 in order, including the initial command. Five replies complete here. The sixth completes in the [GPIO checkpoint](power-gpio.md). The power reply starts with words 0 and 7. Their application meaning remains unknown. The two selector reads at `0x80200070` use modeled zero. No external host participates.

The power task resumes and acquires handle 94 for the same GPIO endpoint seen in the [earlier lookup](second-log.md). This establishes progress beyond the host call even though its reply status is undocumented.

## Reproduction

Run the [cold replay](health-retry-clock.md) with `--through-power-host`. For archived checks alone run both commands from the project root.

```sh
python3 -B offline/check_power_host.py
python3 -B offline/check_host_replies.py
```
