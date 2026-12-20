# Partition 47 starts its service during HEALTH's network wait

The [previous replay](health-network-wait.md) ends after HEALTH starts its third 125 ms wait. A new cold execution matches that entire prefix and [5,982 more events](health-peer-queue.ndjson.gz), through the eighth wait. The worker that had attempted a store at local `0x502c` registers `nvdimm_service_queue` and `nvdimm_service` before HEALTH's third wait expires.

## Page ownership and initialization

Partition 47 allocates a private page on handle 82 and a local view on handle 83. The source and view are both type-4 objects in the caller's namespace. Operation 21 binds them. The verifier checks their extents, the initially unbound state, both resulting links and the entire coarse translation table. The resulting page spans `0x5000–0x5fff` and translates to simulated physical page `0x26228000`. This is ordinary queue storage. The register model for the separate NVDIMM monitor remains synthetic.

The queue code provides an independent explanation of the first write.

* An isolated execution at `0x13ee0` passes the service name, request size 136 and response size 392. The sizing loop chooses eight entries of width 256. The next size, 16 entries, would occupy 4,264 bytes.
* With eight entries, the header occupies 12 + 8 × 4 = 44 bytes. Native layout arithmetic with an isolated one-page input predicts a 2,108-byte fill at `0x502c`. A four-entry control predicts 1,068 bytes at `0x501c`. These slices skip allocation and synchronization. They supply no return status for either.
* The cold run observes the eight-entry prediction at the first store. ARM instruction `0x1782b98` stores R5, R6, R7 and R12, then advances R3 by 16. The previous checker accounted only for the first word. Four zero words on zeroed storage could mask that omission. The new observer checks all 16 bytes, all untouched page bytes, both views and writeback before the next instruction. A separate test uses nonzero storage, four distinct words, damaged neighbors and an incorrect writeback value.
* The next supervisor call sees the same page through both mappings. The registration descriptor offers source 82, mutex 84 and ready semaphore 85. The queue and service registrations return zero. The service worker posts receives for endpoint 87 and semaphore 85, then blocks in operation 56. This establishes the registration path in the emulator. It does not establish the presence of NVDIMMs on the server.

## HEALTH's actual retry path

Five more wakes occur between counters 34,452,042 and 34,952,042. HEALTH resumes with its earlier frame and timer. At `0x1881864` the counter takes values 2 through 6 before increment. At `0x18818bc` it takes values 3 through 7. R7 names `NetworkService` and the lookup returns 138 each time.

Isolated branch tests show that status 138 selects another wait. Counts below 80 go directly to another lookup after the wait. The comparison at 80 leads to a diagnostic path. If those calls return normally, the code at `0x18818a8` clears the counter before another lookup. The cold replay has not reached that path. There is no demonstrated ten-second exit from this loop. The practical dependency is the internal service provider.

## Limits and reproduction

The modeled empty volume, host transport failure, busy peripheral, board inputs and simulated clock are unchanged. No network packets are sent externally. HEALTH has yet to create a fan task in this boot. The next pending transfer is the original I²C service transaction. It must be matched to both original request records and their data pages before the provider and STACKVAS tasks can be followed further.

Use the [cold verifier](health-retry-clock.md) with `--through-health-peer-queue` and a separate stock reference. The [diff](health-peer-queue.diff) changes only a temporary Python harness. Run `python3 -B offline/check_peer_queue.py` for archived checks and eight negative controls. Only the cold replay checks the live simulated object links and page contents. The isolated ARM tests also require the stock reference.
