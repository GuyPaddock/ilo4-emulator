# The first host exchange and hostService publication

The [host lookup](ilo-client.md) now leads to a complete local request and reply. Partition 17 starts four children and the last registers `hostService`. This supplies the name that the [power manager previously failed to find](fan-retry.md). The run stops at the registration reply. We still need to observe the power manager acquiring the endpoint, its own `pwrmgr_api` publication and the fan worker consuming grounded thermal records before the first cold-start PWM dispatch.

## What executed

| Boundary | Evidence in the scheduled ARM run |
| --- | --- |
| Host send | Task `0x2361e000` uses handle 118. Client record `0x23569300` and receive record `0x240bb340` link to each other. The provider pairs handle 67 while 68 stays queued against the same endpoint. |
| Work dispatch | Worker 1 takes the request and rejoins semaphore 233 behind worker 2. The head and second request exchange places relative to the earlier two-worker wait. |
| Return | The provider replies on the paired record. The original sender and receiver records exchange roles. The provider posts again and waits. At both recorded provider boundaries the same fan owns its semaphore and remains in state 21. |
| Child activation | The host starts `p84_pwr_mon`, `p84_log_data`, `health_led` and `hostService_VCom` on handles 123, 129, 135 and 150. The log child resolves `IODDPT` through handle 144 and blocks on its driver. The subsequent service publication requires no invented DPT completion. |
| Registration | The scheduled VCom child at `0x23607000` enters at local `0x10c18`, matching the earlier isolated constructor. It registers handle 154 in slot 211. The reply transfers one object and returns zero. |

For each direction the observer checks all 67 ordered word stores against the 268 source bytes, the final count store and the resulting 4 KiB destination page including the descriptor. The expected page is constructed separately and never written into the guest. The request and reply have different payload digests. This checks delivery and leaves the application meaning of individual fields open.

## Modeled inputs and limits

The two guest aliases of the existing synthetic ASM buffer resolve to physical page `0xd0000000`. The worker maps local page `0x1000` on a byte write at offset `0x27a`. The host maps local page `0x7f000` on a halfword read at offset `0x14`. These are different offsets. Sharing the page does not establish a producer-consumer relationship between these accesses.

At physical page `0x80000000` the model discards a byte store at offset `0xe1`, supplies zero for the log child's halfword read at `0xbe` and records its discarded store of `0x33`. Unexpected register operations stop execution. In a separate exploratory fork from the same pre-lookup state, substituting `0xffff` changed only the recorded read and subsequent store to `0xffff` among the 228 events. Both forks reached registration. This comparison covers two inputs and the recorded fields only. It gives no evidence for the physical register value, peripheral side effects or later behavior. The packaged replay uses zero.

## Reproduction

Run from the project root or the extracted post-publication bundle. The first command checks the [archived suffix](host-service.ndjson.gz) and 12 negative controls. The second applies the [extension](host-service.diff) to disposable emulator sources and compares the fresh execution with the saved events, including the preceding 515-event lookup.

```sh
python3 -B offline/check_host_service.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-host-service
```

A clean extraction reproduced all 515 lookup events and all 228 host events. The checker rejected all 12 altered host cases. The alternate halfword experiment used a fork of the pre-lookup state and was separate from this fresh startup.
