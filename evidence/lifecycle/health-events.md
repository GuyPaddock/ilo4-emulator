# HEALTH event 126 during service startup

## Result

HEALTH can resume its event lookup after a five-second delay with the same timer object, stack and local request descriptor. In this exploratory boot it repeats that lookup twice. The event provider is still working through its directory initialization. These waits belong to service discovery. The fan task has yet to run in this boot.

| Modeled board counter | Native observation |
| ---: | --- |
| 9,077,042 | After releasing all three reload locks, HEALTH has requested event 126. Its first lookup of `iLOEvents` returned 138. It waits on timer 66. |
| 14,077,042 | HEALTH wakes, makes another lookup and gets 138. Another client runs before HEALTH reads the result and starts its next wait. |
| 19,077,042 | HEALTH wakes again. This time the lookup, status 138 and the third five-second wait occur within one dispatch. |
| 19,077,043 | The first idle clock callback selects a different task. The third HEALTH deadline is pending. |

The 38,716 additional events include 7,413 partition resumptions. The two completed delays each span five million modeled ticks. The fixed-point timer advances by exactly five seconds per wait. The emulator checks the saved stack pointer and program counter during the wait and on dispatch. These measurements do not establish physical controller timing.

## Evidence and limits

The [reload inputs](health-reload.md) remain unchanged. The model supplies board samples, isolated service transport, empty inventory and empty UEFI headers. The host transport failure is an exploratory input. The clock driver supplies simulated interrupts and samples an already busy peripheral on the previous 1,000 µs grid. The stock kernel handles task selection, timer state and service lookup. HEALTH does not receive an invented handle or a successful reply.

The provider returns 209 from its first two filesystem lookup helpers and enters the third directory call for `i:/vol0/kerberos`. Its own timer 49 has about 78.185 ms left at the checkpoint. The most recent VFS call recorded a countdown of 14. The older run that demonstrates event publication uses a different sequence of HEALTH requests. Its handles and retry counts cannot be reused in this boot.

## Scheduler changes

* The replay matches 120 interrupted timer starts to waits by task and timer identity, including seven that lead into idle. A task can block into idle after preemption. In that case the recorded remaining interval precedes the idle callback, so the checker compares the original deadline and timer identity across that transition.
* The platform read model stops participating once HEALTH releases the reload locks. A different task in the UEFI partition can wait on timer 47 without being mistaken for the header reader on timer 82.
* A filesystem worker can be switched out after posting an unpaired receive. The model checks its queue link and ownership. It verifies same-page paths and short and long payload copies against the captured client buffers. The native log worker can complete deferred transfers while different peer tasks run.
* The `json_dsp.elf` task obtains its shared FYI table through the resource manager. The kernel restarts operation 21 three times with the same four arguments. The replay checks the partial page table at each restart and all four mappings on completion. The model retains the observed occupied slots and nonzero status words. A slot name alone proves nothing about whether a named worker exists.

## Reproduction and next dependency

Run the [event replay](health-retry-clock.md) or check the [archived events](health-events.ndjson.gz) with `python3 -B offline/check_health_events.py`. The [emulator changes](health-events.diff) apply only to the temporary Python harness. The original platform and reload commands remain available.

Continue timer 66 alongside the remaining provider directory requests. Check registration by the actual event worker, transfer of the endpoint to HEALTH, the 40-byte exchange and the return to the event caller. A real thermal table and a native scheduled fan child remain separate prerequisites for PWM comparison.
