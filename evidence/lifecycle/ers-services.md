# ERS service calls and nine idle deliveries

The [continuation](ers-services.diff) starts inside the final [readback](ers-readback.md) turn, immediately before the first handle 50 submission. The [recording](ers-services.ndjson.gz) contains 459 more events. No new hardware values are supplied at this checkpoint.

## Local IPC and peer selection

ERS task `0x24f5b000` submits three operation 152 calls to InetServer. The second uses descriptor `0x1fece8`. Its 16-byte source is in partition 35 region 4, program header 449. The zero file length makes the runtime contents essential. The [DHCPv6 observer](dhcp6-client.md) now accepts this separate ERS case after checking its own request pair, local handle, descriptor and mapping.

The kernel uses a read-only view of the existing source at `0x24e188b4`. It stores three words at PC `0x200b301c` and the fourth at `0x200b3038`. At `0x200a7558`, destination `0x205243d0` matches the source. All three calls return transport status zero. These are local kernel transfers. They establish neither a network connection nor an address assignment.

The scheduler starts `ers_timers_task` on handle 85. The parent reaches its next traps after five bounded instruction continuations. The replay preserves the register state and checks the five pause PCs. Instruction budgets do not advance simulated time.

The [existing multi-page observer](task-monitor.md) checks five ERS handle 96 exchanges with partition 19. Each request uses 4114 word stores. The 1880-byte reply crosses a page boundary after 1040 bytes. Receive 122 is reposted after every exchange. Three PJFS command sequences of 8, 12 and 9 include three 22-byte reads. Paths and payloads are omitted.

## Clock and next input

The first delivery advances the modeled counter by one microsecond. Eight busy samples on the configured grid add 8000 microseconds. The final clock is 555871310446 Q32 ticks, leaving 145968758 ticks or **33.986 simulated ms** before fan timer 407. No fan wake or PWM dispatch occurs here.

Partition 27 makes two 144-byte OEM requests with 272-byte replies. The transfer observer identifies the client from the paired request. The same selected worker can serve different clients. The parent then submits a 24-word startup notice to its address-space handler. The handler's name alone does not establish a fault.

The final instruction at `0x1222c` requests a byte at local `0x1f100af`, physical `0xc00000af`. The [console continuation](console-start.md) models the byte separately.

## Reproduce

Use the [cold runner](health-retry-clock.md) with `--through-ers-services`. The [checker](../../offline/check_ers_services.py) verifies task identities, descriptors, stores, clocks and the pending read with twelve negative controls.

```sh
python3 -B offline/check_ers_readback.py
python3 -B offline/check_ers_services.py
python3 -B offline/check_fan_deadline.py
```
