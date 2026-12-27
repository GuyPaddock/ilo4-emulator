# IP-to-ROM task resumes after autodet

The [11 turns](ip-return.ndjson.gz) after [autodet suspends](board-wait.md) add 153 events. They end at delivery of the request to open `i:/vol0/cfg/ilo.bin`. The [power manager continuation](power-host.md) follows this caller through four completed reads.

## Scheduled execution

1. The OEM worker posts request 386 against child handle 379. It fills 2,108 bytes starting at local address `0x10102c` and registers `OEM_service_queue`. Its child blocks on semaphore 372. The parent posts receives 377 and 391 against semaphores 376 and 390. The [replay extension](ip-return.diff) checks the linked records separately from ordinary endpoint receives.
2. The priority-10 `IP->ROM` task uses handle 338 for the same endpoint as [earlier NetworkService clients](eeprom-queue.md). At the destination descriptor load the current kernel task is already the receiver `0x2250f000`. The transfer still belongs to sender `0x2407c000`. Both linked requests, descriptor cursors and all three backing pages are checked. The 860-byte request splits after 316 bytes. The reply reverses the records and reaches the original caller.
3. The caller sends a 12-byte GPIO message with words `0xde1`, `0x20`, and 4. The [earlier call](second-log.md) used `0x2000` as the middle word. At simulated address `0xd1000004` the worker changes the retained value from `0xa0` back to `0x80`, then returns 515 zero bytes.
4. The kernel selects the PJFS worker during the client's operation 152 on handle 50. The client supplies its descriptor on the same backing page used for the network call. Its read-only path resides on a separate page. The worker receives the 72-byte header and 20-byte path including the terminator.

The network transfer stays inside the emulator. It establishes neither a DHCP lease nor a physical link. The GPIO bit's physical function remains unknown. The simulated filesystem and the preceding synthetic board inputs still condition this path.

## Fan timing and next dependency

The last idle delivery is at 555,342,900,620 Q32 units. At this checkpoint the [deadline checker](../../offline/check_fan_deadline.py) found 137,318,694 units, or 31.972 simulated ms, remaining across 13 traces. No intervening fan dispatch or timer rearm appears. The next step is to follow the selected PJFS worker through the reply and resume the scheduled clients. Acquisition of `pwrmgr_api`, populated thermal records and the first continuous PWM dispatch remain open.

## Reproduction

Use the [runner prerequisites](health-retry-clock.md). The [trace checker](../../offline/check_ip_return.py) uses earlier endpoint and latch records and rejects ten altered fields.

```sh
python3 -B offline/check_ip_return.py
python3 -B offline/check_fan_deadline.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ip-return
```

A separate cold start from a clean extraction reproduced all 153 events and the 334 preceding board events. The final checkers were rerun against this fresh log after adding the earlier endpoint and stack-pointer controls.
