# HEALTH platform reload and event registration

The [populated branch](fan-volume.md) shares the checkpoint and changes the storage replies. It reaches an earlier event wait with all three locks held.

## What this branch tests

The [earlier sweep](health-platform-record.md) separated semaphore creation from fan presence. This follow-up asks what HEALTH does with those same locks if UEFI finds no platform volume. The workload uses the same stock application and kernel, zero selector, existing simulated ASM SRAM, preinitialized `APM` record with flags zero and isolated PMCI handler. Its read source has no connection to a device or firmware file.

Three runs share a cold checkpoint before the first record exchange. The verifier checks the common event digest against the earlier sweep and the entire sequence up to the first modeled header read against its ASM continuation. It compares all subsequent events to the archived traces.

| Run | Header input | Host input | Stopping point |
| --- | --- | --- | --- |
| `wait` | Empty | Ordinary service lookup | HEALTH waits for `hostService` while holding all three reload locks. |
| `empty` | Empty | Modeled transport failure | HEALTH releases all three locks and waits for `iLOEvents`. |
| `retry` | First read fails once, then empty | Same modeled transport failure | The native client reissues exactly the failed read. The later sequence agrees with `empty`. |

## Real instructions and simulated inputs

**UEFI client.** The client at UEFI-local `0x21f80` constructs the read request. The model recognizes only its 276-byte packet at the observed synchronous call with a 1,032-byte response capacity. It supplies transport result zero, the status byte at response offset 4 and 64 synthetic bytes of `0xff` at offset 5. Other bytes retain their previous contents. This replaces the service transfer for those reads. It does not exercise a storage controller, identify any physical flash contents, or establish that a real DL380 would have an empty volume. The model has no write path.

At `0x10938`, a nonzero status leaves the address unchanged. After a successful empty read the client advances by 64 KiB. It checks the header for `_FVH`. A separate isolated test changes the response bytes to establish the copy extent and status propagation. Repeated errors left the scanner on the same address in that bounded test. A permanent error therefore cannot be treated as interchangeable with empty data.

**Timing.** HEALTH uses the native kernel to send three UEFI requests. The first query was already covered by the preceding checkpoint. Each of the next two triggers three scans of 128 header positions. Each scan returns 3 under these inputs. The caller requests two retries and a 100 ms delay. It waits even after the final attempt. The same UEFI timer handle 82 accounts for all six waits. No reply bytes or deadlines are injected into HEALTH.

The scheduler advances the modeled board clock to the next native deadline when an application task repeats during these waits. The kernel callback and dispatch code run. Four peer timer arms span a switch before the corresponding wait. Their guest packets, timer records, ownership and remaining intervals are checked across the switch. The model omits time spent on individual storage reads. The 600,000 counter increments across all six waits describe simulated time only.

**Return transfer.** On the first delayed reply HEALTH's address-space prefix has changed from `0x18000000` to `0x04000000`. The receive descriptor retains its local address and translated page. The emulator checks the original page translation, request pairing and transfer count. HEALTH sees the identical 152 bytes after resuming. Both delayed responses begin with status 3. At HEALTH-local `0x69658` the platform load routine returns zero. This return alone cannot prove a usable platform table.

The ARM926 Fast Context Switch Extension (FCSE) gives low application addresses a prefix before page translation. Here the emulator combines that prefix with HEALTH's local address. Both versions map to the same simulated physical page, `0x22928000`. At HEALTH-local `0x99ff8` the observer reads 152 bytes at the resumed stack pointer plus 12 and compares them with the saved service reply. The two delayed replies have the same recorded digest in all three runs. No payload relocation was observed. Continuing to use the old prefix after HEALTH resumes could direct a reply to the wrong task.

| UEFI query | Timers started by other tasks before the reply | HEALTH prefix at send and resume |
| --- | --- | --- |
| 2 | 49 and 63 | `0x18000000` → `0x04000000` |
| 3 | 86 and 47 | `0x04000000` → `0x04000000` |

The four numbers identify timer handles in different tasks. They have no connection to fan channels. The last service lookups from those tasks were as follows. All returned 138.

| Timer handle | Task partition | Last lookup before the timer started |
| --- | --- | --- |
| 49 | 25 | `__ghs_VFSClientConnection` |
| 63 | 34 | `smif_service` |
| 86 | 26 | `NetworkService` |
| 47 | 41 | `NetworkService` |

The [trace checker](../../offline/check_reload_trace.py) matches the switch at timer operation 70 to the same task and handle. It separately compares HEALTH's dispatch records before the send and on resumption with the UEFI reply observer.

Each task starts a 125 ms timer, loses the CPU, then enters its wait with about 115 ms left. Restarting the full delay would change the schedule. The trace establishes ordering but does not identify any of the four timer operations as the cause of the prefix change.

**Host dependency.** HEALTH asks `hostService` for command 9 and key `CQSBKT`. Its client initializes the response status to 1. In the control, the original lookup returns 138 and HEALTH requests a 125 ms timer. In the two exploratory continuations only, the model returns transport result 12 immediately and leaves the reply buffer untouched. This is an explicit failure assumption. It does not establish the real timeout, key contents or a host reply.

**Reload result.** In both failure continuations, stock HEALTH releases host lock 90, then reload locks 86, 87 and 85. The write observer hashes each store to the three observed platform pages with its PC, address, width and value. It checks that HEALTH owns the reload locks while writing. After release, the guest and backing pages agree. Of 12,288 bytes, only the byte at offset `0x1f40` is nonzero and its value is 1. The descriptor at `0x1f50` is zero. This data cannot stand in for the server's six-fan configuration.

**Next dependency.** At `0x699cc` the native caller requests event 126. The `iLOEvents` lookup returns 138. HEALTH blocks on timer 66 for five simulated seconds. An isolated return-site test confirms a retry while the endpoint remains unbound. This delay belongs to event-service discovery. It provides no measurement of a fan-control interval. The fan constructor remains downstream.

## Next implementation boundary

Advance the scheduler through the event retry with HEALTH's saved context intact. The independent provider replay already reaches native `iLOEvents` publication on a later schedule. Reuse its ownership and queue checks when the provider runs on this schedule. Require an actual handle transfer, the 40-byte event exchange and a return to the caller. Do not transplant handles or claim delivery from a name lookup alone. Separately qualify the missing platform input before using any resulting fan behavior for thermal comparisons.
