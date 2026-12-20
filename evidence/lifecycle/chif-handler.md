# CHIF handler and the SMIF dependency

## What the isolated ARM tests establish

The [previous logging replay](smif-start.md#optional-logging-continuation) stops at CHIF-local `0x101ec`. The [isolated tests](../../offline/check_chif_handler.py) start the parent slightly earlier, at `0x10198`, with the shared address supplied in memory and a synthetic stack.

* Both constructor choices (`0x10218` and `0x10220`) submit `chif_handler` at `0x13fc0`, priority 127, 4 KiB stack, with output at `0x9b5ac`. A synthetic creation failure branches to `0x10470`. A successful fixture passes the returned handle to the activation call.
* The child initializes 32 records in the 7,296-byte shared area. Each 128-byte record contains a pointer at byte 64 to a distinct 100-byte area. The pointers span local `0x2000` through `0x2c1c`. Starting the whole 32 KiB region at a nonzero value checks that initialization preserves the remainder. At `0x14004` the child requests `IODDOORBELL`.
* The [stock kernel constructors](../../offline/qualification/linked_network_startup.py) install the named driver at `0x200ef4a8` in a circular list of 39. With isolated zeroed board and kernel data pages, its word at offset `0x14c` starts at 1. Calling the linked write callback with selector `-1` and argument zero sets the word to zero. The corresponding read returns zero. Two kernel byte stores at `0x201294fa` write zero then one. This test does not deliver a hardware interrupt or test task wakeup.
* Starting at `0x1023c` the parent writes `0x04000000` at local `0x1f020d4`, reads a halfword at `0x1f020b2` and writes 1 to the first location only if bit zero is set. Synthetic samples 0, 1, 65534 and 65535 exercise the split. The isolated test stops at a log call and separately runs its return site into `0x17464`. The effects of these device accesses on a server remain unknown.

## Cold startup through the first SMIF receive

This continuation uses the exploratory naming and SNTP sequence, simulated board revision 4, RTC bit 24 clear and the 1,000 µs scheduler grid. The task instructions and kernel operations below ran in that environment. The grid and register samples are model inputs. All addresses and handles describe this run.

| Stage | Evidence from the continuous replay |
| --- | --- |
| CHIF parent | After the previous checkpoint at `0x101ec`, the parent uses `0x10220`, receives handle 118 and activates the child. Operation 90 on handle 4 gives other tasks a turn. |
| Handler | Starting at `0x13fc0`, 2,048 stores produce the expected record digest. The child obtains `IODDOORBELL` handle 131. Operations 79 and 78 reach kernel callbacks `0x2001b9ac` and `0x2001ba8c`. The observed count changes from 1 to 0. The continuous observer sees both store instructions. The isolated case checks their memory effects. |
| Waiting for input | The model supplies zero at `0x802000d0` twice. Operation 188 returns zero. Operation 153 leaves the handler in state 21 on the device queue. No interrupt or wakeup has been modeled. |
| Parent resumes | The emulator records a store of `0x04000000` to `0x802000d4` and supplies zero at `0x802000b2`. The parent calls `0x17464` from `0x1027c`. The full archived run covers only this sample. |
| SMIF startup | Constructor `0x177c4` creates `smif_daemon` with handle 234, entry `0x183c8` and a 20 KiB stack. Operation 85 returns zero before `0x1841c`. Constructor `0x185fc` creates `smif_service_TASK` with handle 287, entry `0x17db8` and an 8 KiB stack. Both priorities are 127. |
| Publication | At `0x1881164` the service supplies handler `0x2a244` and capacities 3,148 and 392 bytes. Removing an old name returns 138. Registration returns zero and transfers one endpoint. The directory contains a unique live `smif_service` record at index 198. |
| Ready to receive | Operation 59 uses handles 301 and 304. The posted request is linked to the registered peer. Operation 56 on handle 1 leaves the service task in state 21. The writable descriptor at `0xfe3e4` and buffer at `0xfe48c` lie below the task stack starting at `0x16e000`. Their allocator provenance remains open. |

HEALTH never resumes in this interval. Its second retry on timer 66 is outstanding. Publication establishes that a server is waiting. HEALTH still has to obtain the endpoint, exchange a request and continue initialization. Fan creation and fan outputs remain separate staged tests.

### Two corrections to emulator bookkeeping

* **Page crossings and queued transfers.** Seven 32-byte descriptors at local `0xaff4` span 12 bytes at simulated physical `0x22cceff4` and 20 at `0x22ccd000`. The reply descriptor at `0xaff8` splits 8 + 8. Each page needs its own translation. Three CHIF log sends queue while an earlier BLACKBOX receive belongs to partition 41. On repost, the checker follows request ownership, all 4,164 payload bytes and replies of 4, 8 and 4 bytes. Page comparisons surround individual transfers because device processing also changes a byte at `0x992ba` during a wait.
* **Growing the object table.** The previous observer required a free handle. The kernel instead increases the total from 298 to 299 for BLACKBOX and to 300 for xeplat_service. Both slots already have backing in the fourth leaf after 53 inline entries. The observer checks an empty next slot, stable directory and leaf, exact reference and endpoint. Allocation of a new leaf remains untested.

### Next dependency

A separate exploratory continuation let CHIF look up `uefi_api` and exchange a 292-byte command 1 request and a 152-byte response. At `0x2cb48` and `0x2cb7c` it read offsets `0x18` and `0x1c` in the simulated 32 KiB MRSRAM_ASM region at local `0x172000`. With the current zero-filled fixture, `0x2ce74` then attempted a read at unmapped local `0x1c2000`. Establish the required SRAM fields or a native mapping before continuing. This preview is outside the archived evidence. No replacement page or successful return was supplied.

## Reproduction

From the repository or the unpacked post-publication archive, use Linux and Python with Unicorn 2.1.4. Supply the stock v2.77 reference separately. The archive stores the base emulator source inside `reference-source.tar.gz`. The verifier applies the replay differences to temporary Python source only.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-chif-handler
```

For trace checks without firmware, run `python3 -B offline/check_handler_trace.py`. The [checker](../../offline/check_handler_trace.py) tests [1,722 archived events](chif-handler.ndjson.gz) and rejects 19 individual changes. A fresh run also compares the complete sequence with the archive. The isolated ARM tests require the reference firmware.
