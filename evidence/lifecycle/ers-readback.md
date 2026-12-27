# ERS readback through scheduled PJFS

The [storage checkpoint](ers-storage.md) stops inside an ERS turn before command 10. The [continuation](ers-readback.diff) keeps its 841 events unchanged and records [68 additional events](ers-readback.ndjson.gz). The same modeled storage and board inputs apply. The replay supplies no new service result.

## What the worker did

ERS submitted its pending descriptor at `0x1fecfc`. The kernel delivered the 72-byte header and 20-byte path to task `0x22d3f000`. The [observer](../../offline/ers_command.py) follows the original instructions within that worker turn.

| Observation | Scheduled value |
| --- | --- |
| Worker record and context | `0x45604` and `0x45580` |
| Context word at offset 20 | `0x466e0` |
| Final header word and runtime bound | 0 and 2048 |
| Helper return at `0x1db88` | R0 zero, error word 2 |
| Result at worker offset 204 | `0xffffffff, 0xffffffff, 2` |
| Reply to ERS | Same three words followed by zero, 16 bytes delivered, transport status zero |

The [isolated probe](ers-storage.md#isolated-command-10-dispatch) used a zero initial bound and supplied the helper outcome. Here the worker ran the call with a populated bound. The error came from the simulated execution. The trace does not establish the operation's filesystem name or the condition of physical storage.

## Readback checks

The next commands were 8, 12, 12 and 9. The two command 12 replies returned 2048 and 72 bytes. Both destination buffers matched the corresponding earlier command 13 submissions byte for byte. No comparison was made for the earlier 1292-byte write. The replay keeps the bytes in memory and excludes paths, payloads and their digests from the recording.

The 2048-byte reply crosses a source page boundary after 1312 bytes. At `0x200b2fe8` the kernel requests the second source page at `0x16046000`, backed by `0x22d17000`. The replay verifies the task, paired requests, destination cursor and entire partially updated client page. All 2048 bytes fit in that one destination page. Completion checks include both unmodified source pages, the expected client page, advanced descriptors and released pairing.

## Next boundary

ERS reaches operation 152 on handle 50, slot `0x24c13f00`, descriptor `0x1fece4`. The checkpoint stops before kernel submission. The [service continuation](ers-services.md) checks its descriptors and peer selection. No idle clock delivery occurred during readback. The last measured gap to fan timer 407 remains 41.987 simulated ms. HEALTH still awaits the power manager and initial PWM dispatch.

### Initial observation beyond the checkpoint

A separate continuation saw a second handle 50 submission with descriptor `0x1fece8`. At kernel PC `0x200b3018` the emulator lacked a view of `0x0e2038b4` while task `0x27ffa000` was selected. With the observed ERS prefix `0x0e000000`, the local address falls in partition 35 region 4, program header 449. That region starts at `0x1ff000` with `0xa0000` bytes of memory and zero file bytes. Its source data must be checked in runtime memory.

This resembles the [DHCPv6 local transfer](dhcp6-client.md). The later service replay verifies the request pairing, source length and destination with the extended observer. These observations are outside the recorded 68 events. They do not demonstrate a network exchange.

## Reproduce

Use the [cold runner](health-retry-clock.md) with `--through-ers-readback`. The [trace checker](../../offline/check_ers_readback.py) checks the sequence and eleven altered fields. The byte comparisons require ARM execution.

```sh
python3 -B offline/check_ers_storage.py
python3 -B offline/check_ers_readback.py
python3 -B offline/check_fan_deadline.py
```
