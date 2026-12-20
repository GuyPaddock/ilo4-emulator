# First NVDIMM ADR monitor dispatch

The [exploratory replay](health-retry-clock.md) with `--through-health-adr` continues the [log queue checkpoint](health-log-queue.md) for 83 events. It reaches the ROM service worker with a 20-byte message delivered. HEALTH remains in its 35th network wait. This is an observed scheduling dependency. There is no evidence that the monitor or ROM service is a thermal input or a prerequisite imposed directly by HEALTH.

## What the ARM code does

The kernel starts partition 47's `nvdimm_adr_mon_task` at local address `0x11e24`. In the observed branch, the stock code loads a word at MR80000 offset `0xb4`, then one at `0xb0`. Bit 15 of the first word sets or clears bit 5 of the local word at `0x2c70c`. When bit 30 of the second word is set, the firmware reads `0xb4` again and copies bit 15 into bit 4. Otherwise it clears bit 4. The other bits are preserved.

The six device stores alternate 16-bit writes of 6, 30 and 31 at offset `0x4e` with 32-bit writes of `0x40`, `0x40000000` and `0x80000000` at offset `0x100`. There is also a local halfword store of 31 at `0x2da40`. These are register observations. Their electrical or device-specific meanings are unknown.

**Modeled boundary.** The [device model](../../offline/adr_monitor.py) supplies zero for both inputs in the cold replay. It records the six stores without device effects. The isolated [ARM test](../../offline/check_adr_monitor.py) varies four values per input and two initial RAM patterns, for 32 cases. It executes the literal load and the conditional block separately. It does not supply a successful helper return. Repeated reads in each test use a stable sample. These inputs are synthetic and cannot establish the server's register contents, NVDIMM presence or real peripheral behavior.

## Following the tasks

The monitor receives 138 on a lookup of `debug_fyi`, later posts receive 96 on handle 95 and waits on handle 97. A different task in the same partition obtains `romchf_service` as handle 99. It restarts operation 91 on its own task handle 71. The saved PC points back at the supervisor instruction and r3 advances by 17. The kernel executes the retry and returns to the following instruction. This one observation does not establish a general operation 91 stride.

The sender and partition 22's `romchf_service_TASK` use different address prefixes. The receiver's local descriptor at `0x555b0` is accessed under prefix `0x0e000000`. The observer checks paired requests, sender stack bounds, receiver identity, region metadata, translated DRAM page, both cursor advances and the complete 4 KiB destination page. In addition to the payload and completed descriptors, the next descriptor contains `0x5539c`, immediately after the payload at `0x55388`. The kernel selects the receiver. The stop precedes its response. No ROM operation or device effect can be inferred from the service name.

Run `python3 -B offline/check_log_queue.py --through-adr` for the [archived suffix](health-adr.ndjson.gz) and five further negative controls. The [diff](health-adr.diff) extends only the Python replay. The next dependency is the native service receive and response, followed by continued scheduling toward NetworkService publication. The fan child and initial PWM dispatch remain outside continuous startup coverage.
