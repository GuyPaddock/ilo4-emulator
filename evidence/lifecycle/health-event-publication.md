# Service registration during HEALTH's fifth event wait

The provider registered `iLOEvents` during the same exploratory boot in which HEALTH released its reload locks. A local feeder obtained a reference and sent a message. The kernel paired it with the event worker’s receive. HEALTH itself was still asleep. The next dependency is delivery to the worker, followed by HEALTH’s own lookup and event 126.

## Reproduce

From the checkout or the extracted replay archive, use Python with Unicorn 2.1.4 and the original stock image.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/ilo4_277.bin --through-event-publication
python3 -B offline/check_event_publication.py
```

The first command checks the cold replay against the earlier [event waits](health-events.md) and the [additional events](health-event-publication.ndjson.gz). The second checks only the archive and its seven deliberately altered traces. The [incremental diff](health-event-publication.diff) applies to temporary Python harness code. It leaves the input image unchanged.

## Order of events

| Modeled board counter | Observation |
| ---: | --- |
| 19,077,043 | Previous checkpoint. HEALTH's third delay is pending and the provider is in its third directory call. |
| 24,077,042 | HEALTH resumes the same stack frame, receives status 138 on lookup and starts wait four. |
| 29,077,042 | HEALTH gets 138 again and starts wait five on the same timer, handle 66. |
| 32,916,867 | The feeder's request is paired. About 1.160 seconds remain on HEALTH's timer. The reload locks are still released. |

The continuation contains 104,582 records including 18,863 partition resumptions. The checker joins the third directory call to its earlier start. Calls three through six each make 33 attempts before returning 209. Of their 132 attempts, 113 occur in the new trace. The provider requests activation of 12 children. The kernel runs the service registration paths for `TM_SVC` and `iLOEvents`.

The worker named `EventServiceTask` registers `iLOEvents`. The registration response is zero. The `ILOEVENTS BB Feeder` lookup succeeds before the worker posts its receive. The checker tracks that lookup separately from the later receive. It checks the client and server links in memory, matches the worker's operation 59 on handle 110 to endpoint handle 108, and matches the sender's operation 152 on handle 113 to the resulting receive record. A pair alone establishes neither a completed payload copy nor a reply.

The scheduler also observes a read of the shared VCom status and two completed provider operation 94 calls at task switches. One restart preserves the other arguments and advances R3 by 36. This is the observed step in this schedule. The emulator checks the native results and does not supply either completion.

## Separate client experiment

The isolated ARM test in `offline/check_health_event_send.py` supplies synthetic handles for two cases, an existing reference and a failed lookup followed by success. It skips the actual sleep in that isolated test. For input codes 126 and 127 the stock client caches the handle and prepares operation 152 with a single descriptor of kind 129. Its 40-byte payload consists of ten little-endian words. Word zero is 2, word seven is the input event and the remaining words are zero. Guard bytes on both sides are checked. This experiment stops at the call boundary. Its handles are never supplied to the cold replay.

## Limits

The [reload assumptions](health-reload.md) still apply, including synthetic empty storage, an assumed host transport failure, modeled board input and a simulated clock. The native kernel selects tasks and handles registration, lookup and request pairing. No physical timing, boot success, populated thermal data, fan creation or PWM dispatch is established by this checkpoint. The existing persistent fan regression starts independently.
