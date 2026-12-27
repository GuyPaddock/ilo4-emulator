# Listener worker creation and contention

The [continuation](listener-workers.diff) starts with the outstanding [PJFS request](listener-clock.md) on the timed branch. It adds [622 events](listener-workers.ndjson.gz) and 36 resumed task contexts. It stops after the scheduler selects a lower-priority peer and before the next application instruction. No additional clock delivery or fan dispatch occurs.

## Memory and request ownership

PJFS returns 1,286 bytes and later zero bytes to two requests with capacity 2,048. In each case the 16-byte reply header at `0x541ffc` occupies four bytes of physical page `0x2574b000` and twelve of `0x2574a000`. The pages run in reverse physical order. The emulator verifies the first word before exposing the second page and compares both complete pages against the submitted descriptors and native reply. A later command 10 reaches the existing helper with a 25-byte path. Its observed error is 2. No host file operation is issued.

The IODNETCFG lookup uses a nested output at `0x543004` on the page after the descriptor. The observer compares the page-table entry and live bytes before the ResourceManager accesses it. Local InetServer transfers do not establish an external connection or IP address.

## Scheduling and asynchronous completion

The listener activates four children at entry `0x198fc` with priority 128. Their handles are 253, 294, 235 and 296 in order. Each takes control from the priority-127 listener and blocks on semaphore 234. The observer walks the kernel waiter tree, verifies the backlinks, task states and priorities, and compares the negative count with the queue depth. Each switch returns to the listener. No priority or wait state is assigned by the observer.

Two asynchronous requests reuse handle 316 and the same 60-byte input and output area. The first transfer produces fifteen four-byte return stores. Its callback releases semaphore 315 and returns to the saved PC and stack. The second produces no return stores before control returns to the caller. Its original request remains linked to the receiver. The listener subsequently blocks on semaphore 315, and the kernel selects task `0x25753000` at priority 10. The [next recording](listener-peer.md) follows that task through three local exchanges.

All traffic is internal to the offline emulator. The sequence depends on earlier modeled board and clock inputs. The worker queue demonstrates a native scheduling pattern, without establishing that any of these workers publishes the power service.

## Reproduction

Use the [cold runner](health-retry-clock.md) with `--through-listener-workers`. Run `python3 -B offline/check_listener_workers.py` for the [archived check](../../offline/check_listener_workers.py) and eight negative controls.
