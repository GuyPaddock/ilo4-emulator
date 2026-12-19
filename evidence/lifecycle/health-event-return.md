# HEALTH returns from event delivery

The [publication replay](health-event-publication.md) stops when the event worker has a paired request from the local feeder. Two continuations now carry the same exploratory startup through HEALTH's own calls. Neither injects a service handle or forces a successful event return.

## Worker replies before the fifth deadline

The [first continuation](health-event-delivery.ndjson.gz) records 14,545 events. The worker reuses receive handle 110. The replay checks the sender, both request links, descriptor contents and full client page for each of four replies within the provider partition. The two reply fields are 1 and 22. Their application meaning remains open. The first feeder subsequently waits on handle 111. Three additional queued messages each transfer 40 bytes while HEALTH remains blocked.

The provider tick task obtains a timer through operation 67. The verifier follows the returned handle through arm and wait, so allocation order can differ from the earlier schedule. The standard timer interval is 3,600 seconds. The EEPROM transaction is still pending. A PJFS transfer for BMC command 13 spans two destination pages, with 1,312 bytes on the first and 16 on the second. The replay compares both pages, including untouched bytes.

At simulated counter 33,361,276 the kernel selects the NVDIMM worker. HEALTH still has about 716 ms left to wait. This is the endpoint of the first continuation.

## HEALTH's actual return values

The [second continuation](health-event-return.ndjson.gz) adds 8,216 events. It supplies zero for two reads at simulated physical addresses `0x8000011c` and `0x800000fc` and observes three stores without device effects. The ARM access order agrees with the earlier isolated probe. Partition 47 starts its own five-second timer. Neither the inputs nor the delay establish a real hardware configuration. The SNMP worker reacquires its own semaphore across the checkpoint.

At counter 34,077,042 HEALTH resumes on the saved frame at timer 66's fifth deadline. Its lookup succeeds with handle 91. The verifier matches the returned reference to the provider endpoint. Both messages use the same client request record. The kernel copies ten words each time, with only the first and eighth nonzero.

| Message | First word | Transfer | Saved task word during copy | R0 observed after return |
| --- | --- | --- | --- | --- |
| 126 | 2 | Sender operation 152 | 91 | 0 at `0x7e3ac` and reload caller `0x699d0` |
| 128 | 4 | Queued at depth one, received by operation 59 | 58 | 0 at `0x1780a28` and `0x7e488` |

The checker observes the live register after dispatch separately from the saved task word. Treating 58 as the caller's result would incorrectly predict an error. An isolated test with synthetic returns exercises that distinction separately. Delivery does not establish what subscribers do with either message.

HEALTH reads one byte from local `0x191000` at `0x6e4f8`. Its physical page matches the one seen during reload. HEALTH allocates semaphore 94, offers it as `SAWBASE` and receives status zero. The verifier checks the registration packet and consumed slot. A subsequent lookup must independently establish the binding.

## Evidence limits and reproduction

This is the modeled empty-storage and host-failure branch. The simulated RTC, busy peripheral, USB register model, synthetic NVDIMM inputs and simulated clock remain assumptions. No access reaches physical hardware. The five seconds measure an event-service retry in simulated time. Fan task creation, a valid DL380 thermal table and output from this boot remain unverified.

Use the [cold commands](health-retry-clock.md) with a separate stock reference and Unicorn 2.1.4. The two diffs apply only to the Python replay in temporary storage. For the archived checks alone run

```sh
python3 -B offline/check_event_delivery.py
python3 -B offline/check_event_return.py
```

The checkers include seven and eight negative controls respectively. They verify the recorded relationships. Repeating the cold execution also checks the guest mappings, memory contents and full event sequence.
