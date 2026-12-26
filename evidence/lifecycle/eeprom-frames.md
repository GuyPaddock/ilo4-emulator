# What the EEPROM poll blocks

The scheduled `VascomMsgSvcIlo` task is inside the initializer that precedes the `iLOService` call. The stock code can reach service setup after polling fails in an isolated experiment. The [continuous replay](eeprom-cycles.md) still ends with another poll queued. It has yet to create the synchronization child or publish the service.

## Evidence from the scheduled task

The [observer](eeprom-frames.diff) reads saved ARM frames through the active page tables using the task's stack bounds. It emits a separate [stack trace](eeprom-frames.ndjson) without changing the earlier event streams. The [checker](../../offline/check_eeprom_frames.py) joins the constructor's child handle 134 and initial dispatch to the polls recorded at the [ROM reply](health-rom-reply.md), [PECI timeout](peci-timeout.md) and [I²C queue](eeprom-queue.md).

| Entry in partition 25 | Saved return | Stack bytes added | Role |
| --- | --- | ---: | --- |
| `0x136b0` | `0x17a3ee4` | 44 | Messaging task |
| `0x17ce0` | `0x136c8` | 116 | EEPROM initialization |
| `0x178f8` | `0x17fd0` | 48 | Prepare defaults |
| `0x1779c` | `0x179c8` | 56 | Writeback caller |
| `0x175b8` | `0x177cc` | 36 | Acknowledgement loop |

At poll entry the first four frames occupy 264 bytes. At the call and return sites the five frames occupy 300 bytes relative to the original SP of 843456. This measures the observed frames only. The saved return `0x177cc` identifies the poll before a data request. A separate poll after the loop over data blocks would return to `0x17850`. The two sites have different error handling.

## Isolated execution from the same entry

[The ARM experiment](../../offline/check_messaging_start.py) starts at `0x136b0` with a separate stack and no competing tasks. It checks the same frame geometry before each poll. Stock code prepares three cache reads. For synthetic status 29 it requests three 50 ms delays and then, after ten failed acknowledgement attempts, ten 5 ms delays. These are requested sleep intervals only. The shared bus can take much longer to return each reply.

* Exhaustion returns one at `0x179c8`. The code releases the cache semaphore, records error state and continues. At the next constructor the observed initialization word is `0xad` and both words at `0x5c0b8` and `0x5c0bc` contain `0x8000`. These values depend on the isolated memory inputs.
* Both tested selector values prepare `eeprom SN sync` at `0x185a0`, priority 127, with 5,888 stack bytes. With a simulated handle, the parent issues activation operation 54. The child does not execute in this experiment.
* The parent creates another semaphore and builds `reglink name=SVCSILO_CLNT_SEM` for operation 152. The harness supplies a nonzero transport result of 138. The caller still reaches `0x1880be4` with `iLOService`, handler `0x13178`, priority 127, stack size 16,384 and stack arguments 2, 268, 268. Execution stops at the 128-byte allocation request at `0x17b85e8`. No allocation or service registration is claimed there.
* With a synthetic acknowledgement on attempt one or ten, execution instead stops at the next I²C service boundary. The request contains a zero offset and eight bytes from the cache. The experiment returns no response to this request.

**Model limits.** This experiment uses the mapped stock application's initial data, a synthetic stack, selector and directory handle, a local descriptor buffer, uncontended semaphore operations and simulated child creation and activation. It skips logging and sleeps. The client receives synthetic transport and response words. No success is injected into the scheduled run. Reaching the service call establishes neither a working endpoint nor a bound on cold startup time.

## Reproduction and next dependency

Run `python3 -B offline/check_eeprom_frames.py` for the saved frames and 20 corruption checks. The [full runner](health-retry-clock.md) with `--through-eeprom-queue` compares a new trace and runs both isolated constructor paths and both acknowledgement controls.

Next follow the queued attempt with count seven through the same scheduler. If the remaining attempts fail, compare the native constructor, activation and resource request with these predictions. Preserve contention with the RTC and verify the host and power-manager lookup results separately. The fan also needs populated thermal records for a meaningful first PWM dispatch.
