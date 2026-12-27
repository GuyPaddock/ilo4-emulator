# Configuration round trip and partition 26

The [second log checkpoint](second-log.md) stops after the low-priority GPIO client queues. The [next 57 scheduled turns](provider-config.ndjson.gz) add 654 events. They show the stock application producing data in the simulated filesystem, then using it while serving a client.

## What ran

- The earlier open of `i:/vol0/cfg/ilo.bin` returned error field 2. The parent opens it again and submits an 18-byte write. The simulated PJFS service reports 18 bytes. The worker at `0x24088000` reads the file once and the parent reads it twice. Each client buffer has the same SHA-256 digest as the submission. The check uses the destination pages after native return, separately from the byte counts.
- Task `0x24115000` in partition 26 acquires handle 139 to the [semaphore registered in directory slot 208](eeprom-sync.ndjson.gz). It acquires handle 142 to the [service published in slot 210](ilo-endpoint.ndjson.gz). The [extension](provider-config.diff) carries the broker record from the earlier registration and checks both returned references.
- The client sends 268 bytes to `iLOService`. One receive pairs and its sibling remains queued. The scheduler initially selects the partition 25 parent. The worker does run later. Both transfers have 67 observed payload word stores. The reply reverses the request and receive records.
- The client reads the existing synthetic revision sample 4 at `0xc000000c`, then reads two matching pairs of modeled counter words at `0xc0000098` and `0xc000009c`. It acquires `xeplat_service` and receives a 40-byte platform reply. The trace stops after PJFS receives its 72-byte directory header and 12-byte path for `i:/vol0/cfg`. The directory result is pending.

The 18-byte file originated inside this replay. It cannot establish the configuration on physical hardware. The service reply and the modeled clock also do not establish power-manager acquisition, thermal-table population or PWM dispatch.

## Time to the next fan retry

The [deadline check](../../offline/check_fan_deadline.py) follows the last blocked fan wait in [the EEPROM return trace](eeprom-return.ndjson.gz) across 11 saved traces on the zero PERSTAT and clear media branch. After a failed `pwrmgr_api` lookup, task `0x229ee000` arms timer 407 for 125 simulated ms. Its deadline is 555,480,219,314 in Q32 units. The last recorded idle delivery reports 555,338,601,357. The difference is 141,617,957 units, or **32.973 simulated ms**.

There is no recorded intervening fan selection or rearm. This measures the gap at that clock observation. It cannot predict actual dispatch latency, how many tasks will run first or whether the next lookup will succeed.

## Reproduce

Use the [runner prerequisites](health-retry-clock.md). The [checker](../../offline/check_provider_config.py) joins the previous file-open result, both directory registrations and the new trace. It runs ten negative controls.

```sh
python3 -B offline/check_provider_config.py
python3 -B offline/check_fan_deadline.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-config
```

A fresh cold start from an extracted bundle reproduced all 654 configuration events, the preceding 1,653 log events and the earlier startup checks. The deadline calculation runs separately against the saved traces.

## Beyond the recording

The next observed partition 25 load is a byte at `0xc0000002` from PC `0x126c8`. A separate exploratory continuation used zero from the simulated board page, recorded a store of `0x10` without modeling hardware effects and retained a change from zero to eight at `0xd1000010`. Three priority-190 children preempted the parent. `Reset-VFS sync` and `RESET ILO` blocked on semaphores 341 and 339. `rstreq` reached an unsupported word read at `0xc00000b4` from PC `0x125f4`. No reset was established. These observations used temporary instrumentation outside the packaged replay.

The next step is to verify those register inputs, child objects and waits together before advancing the scheduler. The power manager and initial PWM dispatch remain outstanding.
