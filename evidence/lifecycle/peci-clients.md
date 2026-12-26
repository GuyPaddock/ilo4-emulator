# From feeder dispatch to the first IODPECI wait

These two exploratory continuations share the [monitor startup](peci-start.md) inputs. Neither requires a physical controller. The parent, monitor and feeder are separate tasks. A retry by the monitor does not stop the parent.

## Service requests and feeder execution

The [client recording](peci-clients.ndjson.gz) follows 85 events and ten switches. HEALTH's parent sends a 72-byte header and the terminated path `i:/vol0/cfg` through handle 67. The target matches the PJFS client object. The selected task is the PECI monitor, not the filesystem worker.

The monitor uses handle 166 from its earlier `romchf_service` lookup. The destination local address `0x555b0` belongs to `romchf_service_TASK` in partition 22. The previous observer assumed the remote task was a BLACKBOX worker. The replay now checks both message owners, reciprocal pointers, page translations, transfer lengths, cursor changes and copied bytes with the existing single-page transfer observer.

The monitor sends command 21 followed by zeros in a 20-byte request. At HEALTH PC `0x866e0` the caller specifies 276 bytes for the response and has cleared 280 bytes of stack storage. The ROM worker presents 280 bytes. The kernel copy observer checks the declared length and actual transfer separately. The first three returned words are `21, 0, 0xffffffff`. At `0x866f4` the transport succeeded. The caller takes the third word as its result and follows the negative-result branch to the five-second retry call at `0x2e4f0`. Timer 186 has exactly `5 << 32` remaining in Q32 units. This is a service retry, unrelated to fan damping.

While that exchange proceeds, the scheduler selects the feeder at `0x2f3d0`. Its stack pointer drops by 32 bytes. Its first call reaches `0x8a868` with return address `0x2f40c`. It obtains BLACKBOX handle 184, receives status 138 for the separate `BB_VCOM_MSG_Q` lookup and queues a request on the BLACKBOX endpoint. The replay checks the pending node's owner, parent and backlink. Delivery remains open.

PJFS returns 28 bytes for the directory query. The initial `i:/vol0/cfg/cpu.bin` request receives transport status zero but reply fields `0xffffffff, 0xffffffff, 2, 0`. This describes the simulated filesystem only. The parent prepares a 12-byte command-4 request to xeplat with room for a 40-byte reply. The client checkpoint ends before dispatch.

## Platform name and device wait

The [wait recording](peci-wait.ndjson.gz) adds 181 events and 21 switches. The existing xeplat worker returns a 40-byte reply containing `ProLiant Gen9`. The parent has the shared FYI page mapped. The replay checks its descriptor without claiming the parent read it during this dispatch. The service itself reads the simulated FYI page.

The caller checks the status word, then reads offsets 8 through 36 in four-byte steps. At `0x7dcb8` the observer compares all 32 destination bytes against the name field and ends the read watch. Later code reuses the stack addresses. Keeping the watch active beyond the copy previously misclassified unrelated reads as changes to the reply.

HEALTH then issues nine more PJFS requests in the emulator. Commands 18, 8, 8, 13 and 9 yield a directory result, another failed file request, a successful file request, a 280-byte result and a close. The next sequence repeats 18, 8, 13 and 9. Neither the simulated file nor these responses establish the server's actual configuration.

| Recorded action | Evidence and limits |
| --- | --- |
| Register setup | HEALTH stores `0xffffffff` at simulated physical address `0x80000404`. The emulator returns the previous store of `0x80` when HEALTH reads `0x8000040c`. Retention is an assumption. |
| Request | HEALTH writes a zero byte at `0x80000580`, then `a5 00 05 01 00 01 00 00 00 42` starting at `0x80000500`. Operation 188 on handle 165 succeeds before the store of `0x010a3001` at `0x80000400`. The emulator records stores without generating a hardware response. |
| Device wait | Handle 191 references the same type-8 object and driver as handle 165. Operation 153 first returns 225. After arming timer 66 and posting request 190, HEALTH blocks on handle 191 in state 21 at priority 190. The kernel selects another task. |
| Timing | Both wait nodes link back to HEALTH and their respective queues. The deadline minus the current kernel clock is `1 << 31` Q32 units, exactly 0.5 simulated seconds. This interval is independent of the monitor's five-second retry. Neither expiry nor device completion has been observed at this checkpoint. |

## Next dependency

Follow native timer delivery with no modeled device completion. Check which request wins, how its sibling is withdrawn and whether HEALTH restores priority before another transaction. A device-success branch needs independent evidence for the register contents and completion signal. No native fan task or PWM output has been reached on this path.

## Reproduce

Run from the repository root with assertions enabled. Each checker compares saved observations to the preceding task identities and rejects 16 altered copies. The second checkpoint depends on the first.

```sh
python3 -B offline/check_peci_clients_trace.py
python3 -B offline/check_peci_wait_trace.py
```

For actual ARM execution use [the cold replay](health-retry-clock.md) with `--through-peci-clients` or `--through-peci-wait`.
