# From HEALTH's SMIF lookup to its first interface child

The [WHEA continuation](chif-whea.md) ends when HEALTH acquires handle 100. The extended replay follows stock code for another [358 events](smif-transfer.ndjson.gz). HEALTH gets a successful channel registration reply and creates `eh_intf_servicer`. At the checked endpoint this task is suspended. There is no continuous fan-worker execution or PWM output yet.

## What executed

The stock kernel routes three command 2 requests to the same posted receive. Each request has a 3,148-byte payload and reserves 392 bytes for a reply. The task order and the two queue entries come from the kernel. The replay supplies no service response or task selection here.

| Caller | Handle | Name and channel | Last observed result |
| --- | --- | --- | --- |
| Embedded media | 97 | `embmedia_service`, 18 | Direct delivery, reply and resume |
| HEALTH | 100 | `eh_intf_daemon`, 16 | First queued, reply and resume |
| BLACKBOX | 132 | `bb_chif_service`, 17 | Second queued, delivered, old queue name removal returned 138 |

* The [observer](../../offline/smif_transfer.py) checks reciprocal request ownership, kernel cursors and full destination pages. The first copy splits at 2,932 + 216 bytes. The kernel also updates the third descriptor's pointer to the end of the buffer. Later receives use the posted worker's operation 59. Operation 66 copies the reply to the caller. The observer checks the original physical frames and reply bytes when each client resumes.
* The server dispatches at `0x2a244`, takes the command 2 branch at `0x2a2a8` and reaches `0x10674` with the caller's name and identifier in a 76-byte slot. Three successive slots are observed starting at index 1. The two completed calls return zero at `0x2a2c4`. The checker interprets only the command and status in the replies. It compares the remaining bytes for reproducibility.
* The worker maps a private RAM page and allocates synchronization objects before removing each queue name. For the first two calls the replay retains the original allocation evidence across a switch, rechecks the page and object bindings, and follows registration of `CHIF_SVC_MSGQ_18` and `CHIF_SVC_MSGQ_16`. HEALTH's registration uses source 369, mutex 371 and notification 372. The server returns a reply before the kernel selects HEALTH again.
* HEALTH resumes at `0x1780a28` with R0 zero. Its next two operation 21 mappings bind source handles 106 and 107 to RAM views 109 and 110. Operation 24 creates task handle 111. At the next send to handle 46 the object points to `eh_intf_servicer`, entry `0x2a480`, state 4, stack bounds `0x2000..0x3ec4`. The page translations are `0x22a19000` then `0x22a18000`. The queued peer belongs to HEALTH's `AspaceErrorHandler`. The checked replay ends **before** submitting this seven-row object list.

## Evidence limits and next dependency

This remains the exploratory cold configuration. It inherits the simulated SRAM layout, board reads, clock and kernel execution environment. The emulator exposes existing page translations to Unicorn and allows partition 40 a longer bounded instruction slice to reach its next trap. The slice does not assign a hardware duration. The [earlier preview](smif-queue-preview.ndjson) corroborates the overlap in descriptor fields and the HEALTH request digest within this model. Neither trace is a physical capture.

A [separate 107-row preview](health-interface-preview.ndjson) starts with the last checked event after a provenance label. It exposes the mapped handler stack and returning parent page to the kernel. The receive at `0x1571f8` gains handles 117–120, and the handler replies on handle 53. Later the parent gets status zero from operation 54 on child handle 111 and prepares another allocation. The development fork then reaches a second handoff for task 130, `eh_intf_daemon`, at `0x2a560`. It stops before the second object transfer. The preview combines observations from repeated forks at the same checkpoint. It lacks complete checks on the handler's writes and the children's execution. The packaged verifier excludes this preview from its execution claims.

In the first transfer the new references 117, 119 and 120 point at the task and endpoint slots 111, 113 and 115. Source 1 is already a reference. Its destination 118 points at the same underlying object as source 1. Next, validate these relationships across both transfers, compare the handler and parent pages through the replies, and track child readiness and actual scheduling. Keep the distinction between successful activation and executed task code.

## Reproduce

Use the repository or unpacked post-publication archive with Linux, Unicorn 2.1.4 and the separately supplied stock CP046020 reference. The replay differences apply only to temporary Python emulator sources.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-smif-transfer
python3 -B offline/check_smif_transfer_trace.py
```

The second command needs only standard Python and the archive. The [trace checks](../../offline/check_smif_transfer_trace.py) include 18 mutations of delivery, ownership, channel selection, allocation, reply, order and child state. The [six isolated cases](../../offline/check_smif_transfer.py) exercise command decoding, first-free selection, duplicate detection, descending backing frames, changed mappings, aliasing and a one-byte overrun. Those cases supply synthetic inputs and do not establish cold reachability.
