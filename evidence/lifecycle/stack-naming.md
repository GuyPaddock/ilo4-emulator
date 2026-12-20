# From STACKVAS naming to HEALTH’s first SNTPService lookup

The [cold replay](health-retry-clock.md) now gets through the NetworkService exchange **when two earlier iLOService calls use modeled transport**. In the control, STACKVAS keeps waiting for iLOService through HEALTH wait 69. Both paths use the same stock v2.77 image and earlier [exploratory platform inputs](health-reload.md). Neither path assigns a demonstrated IP address, starts a fan worker or writes physical storage.

## Why the two paths diverge

At HEALTH wait 67 the kernel selects STACKVAS after its five-second sleep. The [observer](../../offline/stack_naming.py) forks the single-threaded replay at the same simulated state. Both processes run the same code through the first naming request.

* **Common execution.** Handle 53 resolves to the root-owned IODNETCFG driver. Operation 178 returns 608 bytes matching the simulated defaults at that instant. The caller processes them before the naming check. The words at offsets 16 and 312 are 0x4f83 and 0x4fa2, both with bit 31 clear.
* **Control.** Both directory replies for iLOService are 138. The saved return addresses include 0x1eefc, 0x10928, 0x125fc and 0x126a8 on both calls. STACKVAS has entered the network constructor but has yet to request the child. The [earlier trace](health-rom-reply.md) is preserved. No retry limit is inferred.
* **Exploratory transport.** The emulator routes exactly two 268-byte calls, commands 29 and 1, directly to the isolated stock svcsILO handler at 0x13178. It supplies synchronous delivery and transport success. The ARM handler produces an all-zero response and then a response starting with 3. The service directory, scheduling and actual availability of svcsILO are unverified for these two calls. The emulator does not register NetworkService or provide its reply.
* **Native continuation under those assumptions.** STACKVAS prepares the name ILO at offsets 124 and 420 and sets both flags. Isolated tests vary the source label and check punctuation conversion, trailing hyphen removal and the 15-character limit. The simulated storage call returns zero. Within the first 4 KiB of modeled SRAM only the two 608-byte slots starting at 1024 and 1632 change. Their stored digests match each other. This comparison does not establish a physical storage format.

## What reaches HEALTH

The stock constructor specifies VascomMsgSvcNw at local 0x12570, priority 127 and a 16 KiB stack. The kernel activates the child on handle 101. The child registers NetworkService_queue and NetworkService. Four earlier lookups failed in this branch. Seventeen clients then obtain references to the same endpoint. The runtime lookup model now follows that registration and recognizes the IODMAC0 driver object. These are internal service calls. No host network, Ethernet adapter, link or DHCP service participates.

HEALTH’s timer expires at the recorded deadline. The lookup returns zero, confirmed at HEALTH-local 0x18818bc. The client queues its request on handle 97 while the worker is busy. The pending tree contains eight senders at that instant. Tree membership alone cannot establish service order.

The [transfer observer](../../offline/network_message.py) checks the paired records, descriptor cursors, translations, whole touched pages, request release and client state. The kernel delivers 18 calls from 17 clients, three directly and 15 from the queue. Each 860-byte request reaches the worker in two pieces of 316 and 544 bytes. The replies also carry 860 bytes. One client’s reply spans two pages. The InetServer observations include two separate input buffers of 24 and 32 bytes and output descriptors with capacity 8192. Capacity does not establish a transfer of that length.

HEALTH receives reply 12. Its request and reply hashes match the first exchange. After resuming with transport result zero, HEALTH looks up SNTPService. The directory reply is 138. The trace stops before HEALTH reads that result. Partition 31 (SNTP) received NetworkService reply 15 but has not yet resumed to process it. **Next test** is to follow that task’s first dispatch and HEALTH’s lookup return. Publication, retries and an actual time synchronization requirement remain open.

## Reproduction

Use Linux and the [replay prerequisites](health-retry-clock.md). Supply the original firmware separately. The first command runs the full comparison. The second needs only the archived traces and Python.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-stack-naming
python3 -B offline/check_stack_naming_trace.py
```

The [trace checker](../../offline/check_stack_naming_trace.py) compares the paired observations, 1,892 exploratory events and 16 negative controls. The [isolated tests](../../offline/check_stack_naming.py) include malformed requests, direct and queued delivery, a split reply, uncleared wait state and a one-byte overrun. The [source changes](stack-naming.diff) apply only to the temporary Python emulator. The simulated clock and child process do not measure physical latency.
