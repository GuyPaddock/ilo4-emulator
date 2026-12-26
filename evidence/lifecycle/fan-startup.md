# Cold HEALTH startup reaches the native fan task

**The stock parent creates the fan task and the scheduler runs it.** The [2,080-event continuation](fan-startup.ndjson.gz) starts at [drive-temperature activation](thermal-workers.md). The fan acquires its original semaphore, reads two empty platform ranges and begins a native lookup retry. The run ends at the first timer wait in that retry. It does not establish a completed fan pass or PWM output.

## Execution chain

| Observation | Evidence |
| --- | --- |
| Synchronization initialization | At `0x64468`, after the native creation call, HEALTH slot `0xc8a6c` contains 87. The kernel record has type 9, depth zero and no owner. [Three observations](fan-publication.log) correspond to the wait, retry and empty reload branches in order. Only the last branch continues to fan startup. |
| Parent reaches the constructor | After `0x15798` in the preceding checkpoint, the same parent reaches `0x1579c`, `0x157a0`, `0x157a4` and `0x157a8`. The last call enters `0x3efac`. This is the actual parent call path, with no jump into the staged constructor. |
| Task registration | The address-space handler accepts the fan task and three other objects. Four blank records become references 399–402. The handler replies before activation of task handle 388 at priority 127. |
| Scheduler dispatch | A native switch selects the task at `0x390d0` with stack bounds `0x1de000` through `0x1dfec4`. The saved frame and first call at `0x9b1d0` match that entry. |
| Acquire | At `0x39114` the task requests handle 87. Operation 153 returns zero. At `0x39118` the same record has depth one and its owner is the newly dispatched task. |
| First pass | Mode is 2 at `0x391c0`. The read at `0x9dd70` resolves to the original released platform page at physical `0x2295c000`. Both 16-bit counts and their sum are zero at `0x9dd88`. |
| Current wait | The fan and parent separately look up `pwrmgr_api`. Both directory replies carry 138. The fan sees that result at `0x18818bc`, arms timer 407 and blocks with `0x20000000` Q32 units remaining, exactly 125 simulated milliseconds. The scheduler selects the parent. |

The observer also watches the five thermal and output sites from the staged fixture and the release path at `0x3942c`. None appeared before the stop. The 125 ms interval belongs to service discovery. It gives no estimate of the fan update cadence. The [next checkpoint](fan-retry.md) follows the return from this timed wait.

## What the platform counts mean

The [reload control](health-reload.md) supplies empty simulated UEFI headers and an assumed failed host transport for the continuing branch. The snapshot after release contains a single nonzero byte at offset `0x1f40`. The worker uses the same physical backing through HEALTH's own mapping. It sees zeros at offsets `0x1f48` and `0x1f4c` relative to `0x18f000`. No task-local replacement table is installed.

Five isolated ARM controls exercise the loop starting at `0x330c4` through `0x331e8`. Each range has a start index followed by a count. The controls vary both counts independently, reverse the ranges' storage order, check the exact record addresses returned to `0x33174` and compare each record after initialization. Zero counts skip this loop. A separate lookup just beyond the combined ranges returns zero. The controls use synthetic record offsets and a distinct data base. They do not identify a physical fan count or prove that filling these two fields would supply a valid thermal configuration.

## Other tasks and modeled inputs

The scheduler also enters `drvtemp`, `encrypt_bmic`, `mc_poll`, `ocsd` and `cpu_crash`. These are task names. Their creation does not imply an actual fault. Each object-table extension stays within an existing leaf. The two millbrook replies use the same observed 52-byte copy and 280-byte reported length as the DIMM client. The drive worker uses the earlier synthetic zero selector at `0x80200070`. The scheduler checks the empty event backlog immediately after the service worker blocks on timer 167. The later drive-worker event uses the same receive object for a reference transfer. The parent receives 67 BLACKBOX replies on its verified stack page. OCSD's `hostService` lookup returns 138.

## A dependency to test next

The launch table names partition 20 `pwrmgr.elf`. The [SNTP trace](sntp-start.md) shows a task in that partition activating the separate `brownout` child, then getting 138 for `hostService`. The same caller makes four more unsuccessful lookups during each of the [first](peci-timeout.md) and [second](peci-domains.md) PECI waits. Each ends with timer 47 and 125 ms remaining. This makes the caller a candidate for tracing the missing power-manager registration. These observations cannot establish that the host lookup gates publication or that the fan will continue immediately after registration.

All previous board, timing, service and input assumptions still apply. No external service has been made available by inventing a successful lookup. The staged fan fixture remains separate. The two next engineering questions are how the actual power-manager service becomes available on this schedule and how to supply a grounded platform definition through the loader.

## Reproduction

Run from the checkout or the post-publication bundle with the [cold replay prerequisites](health-retry-clock.md). The first command checks the recording, the publication observations and 24 negative controls. The second executes the stock code with the [ordered emulator diff](fan-startup.diff), checks the upstream checkpoints and runs the isolated range controls.

```sh
python3 -B offline/check_fan_startup_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-fan-startup
```
