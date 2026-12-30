# Populated startup through NetworkService wait 23

The [cold continuation](volume-retries.diff) preserves the [released table and log exchanges](volume-wake.md) and follows 20 more timer expirations. It reuses the queue, EEPROM and callback observers from the empty-table replay. The [new recording](volume-retries.ndjson.gz) contains 24,526 additional events.

## What changed with the schedule

| Observation | Empty table | Populated table |
| --- | --- | --- |
| Start of wait one, modeled µs | 34,077,042 | 33,780,242 |
| NVDIMM service queue starts and blocks | Wait 3 | Wait 5 |
| First pair of STACKVAS callbacks | Wait 11 | Wait 14 |
| HEALTH lookups split over two dispatches while starting waits 13–23 | 11 | 0 |
| Start of wait 23, modeled µs | 36,827,042 | 36,530,250 |

The [empty trace](health-split-retries.md) still tests preemption. In this run, each of the 20 lookups has one HEALTH resume, a synchronous operation 152 on handle 5 and a successful timer arm on handle 66. The directory returns 138 each time. The retry counter advances from 2 to 22. Six of the new wakes occur 4,295 Q32 units past their deadlines and the other fourteen land exactly on them. The 125 ms interval is a directory retry delay. It does not measure the fan controller.

The [checker](../../offline/check_volume_retries.py) follows the peer registrations relative to the observed waits. Partition 47 maps and fills its queue before posting both receives. During wait ten the original I²C request receives a 1,032-byte reply with status 29. The cache client waits 50 modeled milliseconds and sends a 1,116-byte retry. The observer checks both request directions, including the original descriptors. The GPIO transfer check applies only to ordinary service copies.

The partition 49 client obtains iLOEvents on handle 101, receives its reply, then reuses the request on GPIO handle 102. STACKVAS completes callbacks on handles 75 and 77 during wait 14 and handle 79 during wait 22. Each restores the saved stack and return PC. No external network is involved.

## Remaining path to PWM

All 20 wake samples and the final wait match the full table digest at release, with six captured register fields and the synthetic zero. These are discrete observations. They establish neither continuous immutability nor how the fan task will use that entry. The [populated continuation](volume-stack.md) follows STACKVAS through its startup sleep. The earlier [service publication](stack-naming.md) used empty platform storage. The older route used modeled transport for two naming calls. Later dependencies on that route include SNTP, the host interface, GPIO and PECI before [fan task creation](fan-startup.md). Their ordering on this route remains open.

A successful comparison requires startup-created fan execution, arbitration and a register write tied to grounded inputs. Wait counts, elapsed simulator time and trace length are unsuitable as completion percentages. The staged PWM and five-second hold tests remain separate.

## Reproduce

The archive checker uses Python alone. The cold run requires the pinned stock firmware and Unicorn environment. It also compares the prior cold digest and all three populated recordings before this suffix. Six negative cases alter the table, retry count, descriptor, EEPROM endpoint, reused request and restored stack.

```sh
python3 -B offline/check_volume_retries.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-retries
```
