# DHCPv6 client during the fan wait

The [worker delay checkpoint](worker-delays.md) left the scheduler transferring control to task `0x2256e000`. The [83 recorded events](dhcp6-client.ndjson.gz) follow that task through two different outcomes of the same local send. The last event is an idle clock delivery on wait handle 84. The fan still owns semaphore 87. No initial PWM write has occurred.

## What the kernel copied

Partition 3 is `dhcp6c.elf` in the launch table. Its handle 80 operation 152 switched to InetServer at `0x27ffa000`. The fault in the previous emulator was a missing view of a client data page while the kernel ran on behalf of the receiver.

The [ordered change](dhcp6-client.diff) checks region 5 and program header 88. The range starting at local offset `0x43000` has 32 KiB of memory and no file bytes. Its runtime contents come from guest RAM. The [observer](../../offline/dhcp6_buffer.py) validates the reciprocal endpoints and linked request records, then exposes only the existing page at `0x22553000` read-only to the kernel emulator. The client descriptor selects 28 bytes at local offset `0x437b8`. ARM code issued six word stores at `0x200b301c` and one at `0x200b3038`. At return to `0x200a7558` the destination at `0x205879d8` matched all 28 original bytes. The trace contains store locations and widths only.

## Two outcomes on handle 85

Both operation 60 calls use request `0x225787c0`, receiver `0x2637ed00` and the same five descriptors beginning at local offset `0x43d8c`.

| Observation | First send | Second send |
| --- | --- | --- |
| Request cursor | `0x43ddc` | `0x43dbc` |
| Link on return | Cleared | Both directions still linked |
| Native return path | Callback at `0x17a3f04`, then operation 168 restores the caller's SP | Returns directly to `0x1780a28` |

The emulator observes the kernel's selected return address and steps its existing exception return instruction when the caller resumes directly. It supplies no send result. The client then arms timer 86 and posts record 87 against it. These handles belong to the client. HEALTH's semaphore 87 belongs to a separate namespace.

A successful supervisor return leaves the second send outstanding. The [next checkpoint](client-timers.md) tracks send record 85 separately from timer record 87 across task switches. No outside network, address assignment, physical device response or causal link between DHCPv6 and the blocked power-manager lookup has been established. The earlier synthetic board, clock and peripheral inputs still apply.

## Reproduction

Use the [pinned setup](health-retry-clock.md). The first command checks the archive and 12 negative controls. The second replays startup from the stock reference.

```sh
python3 -B offline/check_dhcp6_client_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-dhcp6-client
```
