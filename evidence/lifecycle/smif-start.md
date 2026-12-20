# HEALTH waits for SMIF during CHIF startup

The [previous checkpoint](sntp-start.md) ends before HEALTH reads the first directory result for `smif_service`. The new replay follows the caller, both users of the shared log queues and the CHIF application. **HEALTH is waiting in the initialization of its EH interface.** It has yet to start the fan worker. Service publication remains downstream.

## Cold execution under exploratory inputs

These observations come from the original v2.77 ARM application and kernel running in the emulator. The same two modeled naming calls, earlier synthetic board inputs and volatile storage assumptions still apply. Neither run contacts a host, network or management controller.

1. HEALTH reads 138 at the directory descriptor plus 20. The saved return addresses include `0x83be8`, `0x2a9a0` and `0x155d0`. An isolated replay from `0x2a970` reaches the corresponding SMIF client call with command 2 and the labels `eh_intf_daemon` and `eh_intf_init`. It skips one logging call in that isolated test. The cold trace establishes the call path. It ends before any successful SMIF transaction.
2. Timer 66 runs for 125 modeled milliseconds. The code compares the next result of 138 with the retry count advanced once and starts a second wait. The first and second comparisons have the same saved callers under different address prefixes. The second wait remains pending at both stopping points. The common retry path can visit a reporting call after 81 waits and resume its loop in an isolated test with synthetic helper returns. The cold replay never reaches that count.
3. During the first wait the logging producer publishes the same record to six queues. Two clients read it via separate virtual mappings. The [memory observer](../../offline/smif_memory.py) checks source and view handles, complete guest and backing pages and intermediate state at supervisor calls. Each producer page has 137 stores before two final stores update the queue. Each consumer advances its position before clearing the sender word. Only `lcq_amail` and `lcq_syslog` were consumed in this interval. Publication to `lcq_health` gives no evidence of fan activity.
4. During the second wait, CHIF's queued request on SNTP handle 74 reaches the provider. The 148-byte reply reuses the paired descriptors. The CHIF initial task resumes and obtains seven named regions. The temporary harness recognizes two more entries from the original board resource table. It verifies reference slots, translated memory and the exact returned bounds. The ARM kernel performs the mappings.

| Resource | Table index | Physical bounds inclusive | Source and view in this CHIF namespace |
| --- | ---: | --- | --- |
| `MRSHMW` | 17 | `0x67fe0000–0x67fe7fff` | 80 → 81 at local `0x1000` |
| `MR82000` | 83 | `0x82000000–0x82ffffff` | 84 → 36 at local `0x600000` |

The emulator permits a longer instruction budget for mapping 4,096 pages and checks every translation. CHIF clears 7,296 bytes of the 32 KiB shared region with 1,824 word stores. The existing model maps this region onto RAM at `0x27fe0000`. The replay checks both aliases, the untouched remainder and store order. The region started at zero, so its digest alone could not show the clear. A separate nonzero fixture verifies the exact extent and rejects a missing final device page.

## Board input comparison

The two branches share state up to the successful `MR800F0` lookup. They supply synthetic halfwords 1 and 0 at `0x800f0f12` for the load at CHIF-local `0x2d094`. Only the set bit calls `0x2d0a4`. An isolated sentinel test confirms the assignment of 1 to local `0x9b7ac` and checks that the other branch leaves its previous value intact. The function also has callers outside this path. Its physical meaning and the server’s actual register value remain unknown.

The [two traces](smif-start.ndjson.gz) contain 2,243 and 2,242 events. The [checker](../../offline/check_smif_trace.py) compares every event, allowing the observed input, helper visit, changed return registers and one additional mapped page in a dispatch. Both reach PC `0x1018c` preparing the same 32-bit store of `0x27fe0004` to physical `0x80200050`. The shift loop counts four right shifts before eight pages become zero, and the code combines that count with the RAM address using bitwise OR. This does not establish the device’s interpretation, activation or response. The comparison ends **before** that instruction runs.

An auxiliary video task also reads the existing simulated zero at `0xc00000a0`. The JSON dispatcher attempts an already established four-page FYI mapping. The kernel returns 37 and the observer checks the mappings are retained. Both are recorded in the continuation.

## Optional logging continuation

The [additional run](chif-log.ndjson.gz) continues only the zero-input branch. A [write-only simulated device](../../offline/chif_log.py) accepts exactly the observed instruction, address, width and value and records the write. Reads and any other store on that page are unsupported. This provisional model omits hardware action, DMA and interrupts. The set-bit branch still stops before the write.

The kernel delivers a 24-word task notice to CHIF’s `AspaceErrorHandler`. This is a startup message with verified paired requests. The handler name alone does not establish a fault. The task creation path yields handle 95 and operation 54 activates `chif_blackbox_logging` at `0x387e0`. The parent and logging child both acquire BLACKBOX references to the same endpoint. Across six waits on semaphore 109, the selected task is the current owner. The caller is blocked with a linked request. The two tasks alternate roles. Each owner completes a 4,164-byte request, receives a reply and releases the semaphore. The [checker](../../offline/check_chif_log.py) follows the request identities, sender handles, selected owners, reply sizes and releases through all 388 events.

The stop is at CHIF-local `0x101ec`, before the constructor for `chif_handler`. The trace has yet to establish that this task or either SMIF task starts. The next work is to follow the constructor, its startup notice and the ensuing BLACKBOX traffic. No successful service lookup or activation should be injected to advance HEALTH.

## Isolated ARM evidence

The [isolated tests](../../offline/check_smif_start.py) use separate authentic mappings to check the following chain. They do not establish that all prerequisites occur together during cold execution.

| Constructor site | Task | Entry | Stack | Priority |
| --- | --- | --- | ---: | ---: |
| `0x177bc` or `0x177c4` | `smif_daemon` | `0x183c8` | 20,480 bytes | 127 |
| `0x18454` or `0x185fc` | `smif_service_TASK` | `0x17db8` | 8,192 bytes | 127 |

Both selector cases are exercised. A synthetic zero result at the daemon’s prerequisite call permits the second constructor. A failure at that call or task creation goes to `0x18768` before activation. Executing the worker entry reaches the shared service routine at `0x1881164` with name `smif_service`, handler `0x2a244`, request capacity 3,148 and reply capacity 392. This identifies CHIF as the application containing the provider code. Runtime availability is still open.

## Reproduce

Use the [Linux prerequisites and stock firmware digest](health-retry-clock.md). The [SMIF](smif-start.diff) and [CHIF logging](chif-log.diff) changes apply only to a scratch copy of the Python emulator. The second command includes the comparison in the first.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-smif-start
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-chif-logging
```

The archived checks need only Python. They include 14 and 8 negative controls respectively. The archived events are a regression reference for this model. They cannot establish hardware timing, actual CHIF activity on the server, thermal behavior or firmware recoverability.

```sh
python3 -B offline/check_smif_trace.py
python3 -B offline/check_chif_log.py
```
