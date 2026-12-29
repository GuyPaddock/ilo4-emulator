# Engine service exchanges after USB resampling

The [prior trace](usb-repoll.md) ends at the successful local lookup of `webconfig`. The [continuation](engine-service.ndjson.gz) follows 18 kernel task switches through two completed service exchanges. The engine is in partition 1, outside HEALTH. Neither exchange establishes a thermal dependency or external network connectivity.

## What executed

The engine resumes at the preceding supervisor return PC. The first call on handle 210 blocks task `0x2247c000` and selects `0x25759000`. The engine's send buffers place the reply immediately **before** the request. During the kernel copy the receiver is already current. Both differences matter to the [transfer observer](engine-service.diff), which verifies the caller and selected task separately.

| Direction | Length in bytes | Observed destination stores | Destination spans in bytes |
| --- | ---: | --- | --- |
| Engine to webconfig | 3,080 | 770 words | 3,080 |
| webconfig to engine | 3,340 | 835 words | 2,796 and 544 |
| Engine to iLOService | 268 | 67 words | 268 |
| iLOService to engine | 268 | 67 words | 268 |

The first three copies use the existing multi-page observer. It compares all affected backing pages against the predicted bytes, checks the ordered stores and validates record links and cursors. The last reply uses the single-page observer. Both routes check the transfer before discarding message contents. The saved events contain transfer metadata only.

The webconfig worker and then the engine each issue filesystem commands 8, 12 and 9. The middle replies have second parts of 10 and 68 bytes respectively. The engine's descriptor is on its writable stack page. Its path comes from a separate read-only mapping. The observer checks the pointer, bounded length and bytes against the submission. The filesystem model supplies the underlying inputs. A completed transfer does not establish the physical configuration.

The engine obtains iLOService handle 211 and reuses its client record. One server receive pairs with the request while another stays queued. The scheduler selects worker `0x24088000`, which waits on handle 233. Worker `0x240a6000` completes the reply. In both exchanges the server posts another wait before the engine runs again. The final local directory lookup returns handle 213. The checkpoint ends before use of that handle.

## Timing and scope

There are 25 mapped entries. One starts the recording, 18 follow switches and six continue the same filesystem worker after a reply. No modeled clock callback occurs. At counter 69,521,562 the fan and power timers still have 88.000 and 311.988 simulated ms remaining. This does not imply zero hardware latency. Neither the fan nor the power manager ran in this interval. The [next experiment](engine-clock.md) compares three schedules from this return. The first PWM command remains unobserved in continuous startup.

Use the [cold runner](health-retry-clock.md) with `--through-engine-service`. Run `python3 -B offline/check_engine_service.py` for the [saved trace and negative controls](../../offline/check_engine_service.py) and `python3 -B offline/check_fan_deadline.py` for the timer chronology.

A fresh stock replay matched all 122 events and the preceding 1,047 USB events. The checker rejected eleven altered fields independently. A run assembled without the extension matched the USB checkpoint and failed the new check because the engine trace was absent.
