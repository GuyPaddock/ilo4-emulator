# Shared I²C queue during fan retries

The first I²C deadline after the [fan retry](fan-retry.md) belongs to the real-time clock (RTC). The EEPROM client is queued behind it. The [17,323 new observations](eeprom-queue.ndjson.gz) cover about 2.052 simulated seconds. The fan makes 16 more unsuccessful power-manager lookups. There is still no cold PWM dispatch.

## Continuous stock execution with modeled peripherals

* At the [PECI timeout](peci-timeout.md), the messaging task had already consumed the response with poll count nine and queued the attempt with count eight. At the fan retry, partition 9's receive record 191 points back to the RTC sender. The messaging request is first in the queue of server object 197. Both clients are blocked.
* Timer 47 is due 20.019 ms later. The simulated clock crosses that deadline by about one microsecond. The worker sends a 1,032-byte reply with status 29 to the RTC client. The request identifies offset nine and line 478 of `rtc/rtc_i2c`. The worker accepts the 1,116-byte EEPROM acknowledgement poll for address `0xa0` from line 207. The RTC client queues again.
* The worker replies with status 29 to the messaging task and accepts the next RTC request before the messaging task consumes its reply. At `0x24d1c` transport succeeded with R0 zero. At `0x175f0` the poll sees R0 equal to 29 and count eight. Timer 189 requests 21,474,836 units of 2⁻³² seconds, approximately 5 ms. The next dispatch reaches `0x175ec` with count seven and queues another request through handle 172.
* At every observed turn boundary the original fan owns semaphore 87 at depth one. The fan and HEALTH parent each receive 138 sixteen times for `pwrmgr_api`. Partition 20 still awaits `hostService` and partition 17 still awaits `iLOService`. This run establishes concurrent waiting. It does not establish that EEPROM completion alone would release that chain.

## Emulator inputs and limits

The [ordered Python changes](eeprom-queue.diff) and [queue observer](../../offline/eeprom_queue.py) retain the peripheral busy model. Idle sampling is capped first at the I²C deadline and then at the next fan deadline. After that the moving 125 ms cap leaves the existing 1 ms sampling interval unconstrained. The schedule is exploratory.

The CPU workers use the same synthetic zero selector as the drive and SPD tasks. GPIO halfword writes at offset `0xb8` are discarded and reads return zero. The ROM worker's handle 97 resolves local page `0x9000` to simulated memory at `0x22ca5000`. Partition 26's handle 137 resolves to the existing NetworkService endpoint. Two 860-byte requests cross a page boundary after 316 bytes and receive replies inside the emulator. These transfers establish no external connection or IP address.

## Separate polling experiment

[Isolated ARM runs](../../offline/check_eeprom_poll.py) start at `0x179c4` with synthetic service outcomes and skip logging and sleep calls. A successful acknowledgement at any of ten positions reaches `0x177d8`. Each error requests a 5,000 µs sleep, including the last. Ten errors return one at `0x179c8`. A transport failure yields 12 at the poll instead of the reply word. The cold run supplies no synthetic acknowledgement. The [scheduled caller frames](eeprom-frames.md) identify this invocation and a separate experiment follows the failure path into service setup.

## Reproduction

The first command checks the archive and 15 altered copies. The second uses the [pinned inputs](health-retry-clock.md) to execute the isolated cases, cold replay and predecessor checks.

```sh
python3 -B offline/check_eeprom_queue_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-eeprom-queue
```
