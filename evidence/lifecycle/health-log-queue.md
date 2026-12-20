# Log service registration during HEALTH's network retries

In the [cold replay](health-retry-clock.md), `--through-health-log-queue` preserves the [wait 30 trace](health-log-open.md) and adds 6,182 events. The stock log task registers seven queues and a service. HEALTH still receives 138 on five more `NetworkService` lookups. No HEALTH consumption of `lcq_health` is visible in this interval. Registration alone provides no evidence that this queue controls fan startup.

## Stock execution under modeled inputs

After the pending file reply and the last log operations, task `0x240ac000` in partition 25 creates seven single-page queues. These are handles within the observed namespace.

| Registration | RAM source | View handle | Local address | Mutex | Ready semaphore |
| --- | ---: | ---: | ---: | ---: | ---: |
| lcq_health | 237 | 257 | `0xf000` | 238 | 242 |
| lcq_ahs | 243 | 244 | `0xd8000` | 245 | 247 |
| lcq_amail | 248 | 249 | `0xd9000` | 250 | 251 |
| lcq_syslog | 252 | 253 | `0xda000` | 254 | 255 |
| lcq_live_logs | 274 | 275 | `0xdb000` | 276 | 277 |
| lcq_snmp | 278 | 280 | `0xdc000` | 281 | 282 |
| LogService_queue | 284 | 285 | `0xdd000` | 286 | 287 |

Handle 257 is a reference to a different record. The six other views come directly from operation 5. The observer verifies ownership, bounds, empty bindings, the page-table change and reciprocal links after operation 21. It admits only a verified page backed by simulated DRAM. The first queue resolves to physical page `0x2409b000`.

The first callback reports four bytes at offset 28, but the ARM instruction at `0x1782b98` stores **16 bytes**. The observer checks the four source words, the increment of register r3 by 16 and both copies of the full page at the next instruction. Each fill starts at offset 28 with length 2,092. At registration the seven distinct pages have identical contents.

For each registration the existing queue observer checks the name packet, region, two synchronization objects and terminal descriptor. ResourceManager receives the packet. The caller's cursor advances 64 bytes and the response word is zero. The service registration separately transfers one endpoint. The log worker posts receive 283 on endpoint 290 and receive 289 on semaphore 287. The second receive belongs to the same task but cannot be used as a service endpoint. Both request records are linked to their respective objects before the worker blocks in operation 56. Later delivery and cancellation of the semaphore receive remain untested.

## Scheduling and limits

HEALTH waits 31 through 35 retain timer 66, the saved frame and 125 ms intervals. All five lookups span two dispatches with different ARM address prefixes. Each result is read from local descriptor offset 20. The resumed code page matches on both dispatches. This check alone cannot identify the physical reply page. The [earlier UEFI transfer](health-reload.md) separately verified the actual receive page and bytes.

At simulated counter 38,160,074 the kernel dispatches `montask` at priority 128 after idle. Its actual instructions run from `0x20090af8` until dispatch back to partition 6. The modeled counter does not advance during that slice. This establishes ordering only. No physical execution time or monitor purpose is inferred.

The stop occurs on dispatch of `nvdimm_adr_mon_task` at `0x11e24` with about 90 ms left on HEALTH's timer. The [next exploratory replay](health-adr.md) supplies explicit board inputs there. The preceding storage, platform, peripheral and time assumptions remain in force.

The [Python observer changes](health-log-queue.diff) apply only to the temporary harness. Run `python3 -B offline/check_log_queue.py` for the [archived continuation](health-log-queue.ndjson.gz) and nine altered-record controls. The [checker](../../offline/check_log_queue.py) also accepts a cold log and compares the earlier checkpoints.
