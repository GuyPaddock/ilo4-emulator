# The scheduled EEPROM poll returns to its caller

The last [queued acknowledgement](ers-wait.md) completes in the continuous startup run. The scheduler resumes the same `VascomMsgSvcIlo` child that issued the request. Its return value at `0x179c8` is **1**. This agrees with the exhaustion branch of the [isolated experiment](eeprom-frames.md).

## What the return means

The kernel copies a 1,032-byte reply back to the messaging task. The transport returns zero at `0x24d1c`, but the reply status is 29. At `0x175f0` the poll still has one attempt left. After the final five-millisecond timer request on handle 189, the scheduler restores the task. At `0x17610` the count is zero. The stack pointer at the caller matches the saved SP in the second frame. The caller has yet to consume the result.

The [27,847 events](eeprom-return.ndjson.gz) include 24 more unsuccessful fan lookups of `pwrmgr_api`. The fan retains semaphore 87 across both the sleep and the return. A second task also looks up that name. Counting requests by name alone would double the fan count. There is no PWM dispatch or observed fan release here.

## Other work during the wait

* The RTC callback uses the waiter recorded at the preceding checkpoint. The [replay extension](eeprom-return.diff) accepts another virtual address for the same page descriptor, with the existing owner and timer checks.
* The partition 10 backup task enumerates the modeled `cfg` and `certs` directories. Its five reads with capacity 1,024 return 1,024, 384, zero, 128 and zero bytes respectively. The checker pairs each header and path transfer with the corresponding reply and checks suspension on handle 4. These are simulated filesystem observations.
* Partition 9 task `0x22ada000` sends 86 log messages to `bb_service` through handle 224. The separate queue worker is `0x22ae3000`. The harness checks the copied 4,164 bytes before retaining the reply mapping. The first reply count is eight and the remaining counts are four. A generic IPC wait would lose the record needed to validate the return transfer.

This is an exploratory run with the earlier synthetic peripheral samples and modeled clock. The stock poll executes through its return without a supplied completion code. The trace ends before cache cleanup, creation of the synchronization child or registration of `iLOService`. A failed poll in this model does not establish an EEPROM failure on a server.

## Reproduction

Use the [pinned environment](health-retry-clock.md). The [checker](../../offline/check_eeprom_return.py) accepts the archive alone or compares the entire fresh stream and exercises 11 negative controls.

```sh
python3 -B offline/check_eeprom_return.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-eeprom-return
```
