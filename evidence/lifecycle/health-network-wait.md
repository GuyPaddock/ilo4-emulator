# HEALTH reaches NetworkService after SAWBASE

## What the stock code does

After the [event return](health-event-return.md), the Resource Manager has consumed the offered semaphore handle 94. The replay locates the unique `SAWBASE` directory record, follows its type-3 link and requires a type-9 semaphore target. HEALTH obtains a fresh reference on handle 95. The kernel lookup checker requires the returned reference to point at that same target, compares the complete reply page and checks descriptor consumption.

The next lookup returns `MR81000` on handle 96. Root resource row 82 and the returned region agree on the inclusive range `0x81000000–0x81ffffff`. HEALTH's local view 36 spans `0x00600000–0x015fffff`. Operation 21 binds the two. The emulator increases the execution budget for this 16 MiB map and checks the before and after object links, page count and each of 4,096 page descriptors. It supplies neither a successful map result nor contents for the device.

HEALTH then requests `NetworkService`. The first three lookups return 138. The same timer object and handle 66 used for `iLOEvents` now carry a different interval. The first wait starts in the dispatch that completed registration.

| Simulated counter in µs | HEALTH action |
| --- | --- |
| 34,077,042 | Previous five-second wait expires. HEALTH delivers the events, binds the region and starts a 125 ms wait. |
| 34,202,042 | First network retry becomes ready. HEALTH resumes and starts its second wait. |
| 34,327,042 | Second network retry becomes ready. HEALTH resumes and starts its third wait. |

The trace records timer expiry separately from task selection. Each time a peer runs before HEALTH resumes. The two resumed prefixes are `0x16000000` and `0x14000000`. The saved stack pointer, resume PC, translated instruction page and instruction-page digest agree. This tests whether a task keeps its execution context across a change in address translation. It does not imply that all of the task's memory is unchanged.

## What the result leaves open

This is internal service discovery. The replay has no live NIC, BIOS or DHCP access. The earlier isolated STACKVAS test identifies a prospective provider. It does not establish publication in this startup. Three unsuccessful calls cannot establish permanent absence or a dependency on a particular physical Ethernet port. The interval does not measure the thermal loop.

The empty platform volume, assumed host transport failure, peripheral inputs and clock model are unchanged. The verifier stops deliberately during the third wait. It has not reached fan task creation. In a separate exploratory continuation beyond this point a partition 47 task attempted a store at local `0x502c` through a mapping the replay did not recognize. Before extending that path, link the page to the correct native region and owner and check the first write. Do not grant general write permissions or manufacture a network reply.

## Reproduction

Run the [cold verifier](health-retry-clock.md) with `--through-health-network-wait` and the separate stock reference. The [Python replay changes](health-network-wait.diff) apply to a scratch directory. Run `python3 -B offline/check_health_network_wait.py` to validate the [saved suffix](health-network-wait.ndjson.gz) without firmware. The checker tests eight deliberately inconsistent copies. Only cold execution inspects all page translations. The firmware-free checks validate the recorded relationships.
