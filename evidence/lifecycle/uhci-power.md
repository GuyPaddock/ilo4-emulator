# USB power task and second GPIO reply

The [18 turns](uhci-power.ndjson.gz) following the [first GPIO exchange](power-gpio.md) contain 178 events. The power task resumes, submits another 12-byte request on handle 94 and receives a 515-byte reply. The GPIO worker stores zero at offset `0x4a`, one byte after the previous store. Its output remains a recorded, discarded write. [The next checkpoint](power-delay.md) follows the caller through a third request and a sleep.

## Scheduled execution

* The previously selected client `0x2260b000` uses hostService handle 143. Command 28 pairs directly. The reply reverses both records and splits at byte 1,400. The [observer](../../offline/power_host.py) checks the original pages, records and complete destination stores.
* The earlier 268-byte iLOService request pairs with receive 67. Receive 68 remains queued. The kernel selects USB parent `0x234b9000`, which activates two children on different turns. The [replay extension](uhci-power.diff) checks each name and local task slot, shared namespace, saved entry, initial stack and priority.
* Handle 155 starts `UHCI Wait Power Events` at `0x17848`, priority 190. It uses the parent's handle 70 and queues an iLOEvents request behind the first sender. The task blocks here. Its name alone cannot establish delivery of a power event.
* Handle 174 starts `UHC Interrupt` at `0x17750`, priority 200. Operation 153 on handle 187 blocks on a device reference tied to driver `IODUHCIHC`. The parent resumes. No interrupt was generated.

## Hardware assumptions

The [USB model](../../offline/uhci_power.py) checks the mapping to `0x80400000` and admits four halfword accesses. Stock code stores `0x60c1` at offset `0x22`, reads offset `0x20`, stores zero at `0x28` and reads offset zero. Both reads supply zero. Both stores are discarded.

The [isolated ARM check](../../offline/check_uhci_power.py) crosses two values at offset `0x20` with sixteen status samples at offset zero. The first read is overwritten immediately. Bits 1 or 2 of the second read take the branch to `0x174b4`. With those clear, bit 0 leads to `0x17650` in the initial mapping. With all three clear the task reaches `0x328e4` with a 22-byte argument. The isolated checks stop at those destinations. They do not establish physical status.

## Partition 18 transfer

While GPIO is pending, task `0x23670000` resolves `MREXROM` to handle 52. Runtime row 14 and the referenced type-4 object agree on the [64 KiB extent](region-catalog.md). The [observer](../../offline/exrom_transfer.py) reads operation 14's four words from the caller's mapped packet. Source `0x24004` spans 16 distinct pages. The kernel copies 65,024 bytes to `0x67fb0000`. All 16,256 destination stores match in order. The source pages remain intact and the last 512 bytes of the initially zero destination remain zero.

The emulator supplies a private volatile buffer for this range. There is no modeled alias, device transaction or persistence. Register reads at `0x80200054` and `0x80200070` supply zero. The store of `0x07fb0085` at the former address is discarded. Partition 18 blocks on its own ten-second timer 47 before GPIO replies. Handle numbers are local to a namespace.

## Reproduction

Run the [cold replay](health-retry-clock.md) with `--through-uhci-power`. Use `python3 -B offline/check_uhci_trace.py` for the archived trace and 16 negative controls.
