# USB logging, media retry and engine lookup

The [fan retry](busy-worker.md) left a USB logging request outstanding. The [next 1,047 events](usb-repoll.ndjson.gz) follow the same schedule for another 37 simulated milliseconds. No further fan or power-manager selection occurs. The emulator reaches a successful `webconfig` lookup in partition 1. This is evidence of service availability to that client. No thermal dependency on the service has been established.

## Task and request ownership

The first HEALTH task in this recording is `0x22a28000`. It receives 138 for `pwrmgr_api` and arms timer 66. This is a different client from the fan worker at `0x229ee000`.

The USB parent receives the previously outstanding reply, then completes 36 more local logging calls. The emulator delivers one modeled clock callback at each of the 37 USB return points. A reply can precede multiple scheduled turns before the sender resumes. The [observer](usb-repoll.diff) checks the latest switch and the number of completed replies before advancing the clock. Other tasks can run without consuming the USB callback.

Partition 25 child `0x24082000` was [created and activated](perstat.ndjson.gz) on parent handle 303. At each resumption the observer verifies the live task slot, namespace and stack bounds. The child sends filesystem commands 8, 12 and 9 on handle 50. The receiver is `0x22d3f000` on request record `0x22d488c0`. All three replies have a 16-byte first part. Only the middle reply has a second part, 68 bytes. The client subsequently waits on timer 319. The trace contains transfer metadata and excludes paths and file contents. These results depend on the existing filesystem model.

## Modeled hardware and observed calls

The [read model](../../offline/usb_repoll.py) checks the scheduled task, PC, virtual and physical locations, page permissions and access width. It allows one read per mapping and rejects stores.

| Physical address | Width | Supplied input | Evidence and limitation |
| --- | ---: | --- | --- |
| `0xc0000304` | 1 | 2 | Continues the [waiting media sample](media-poll.md) at `0x1b9a4`. The media task rearms timer 57 for about 100 ms. The actual device latency is unknown. |
| `0xc0010014` | 4 | `0x800` | Reads the retained USB control model at `0x1d3c8`. This assumes no autonomous change since the previous modeled store. |
| `0x80200070` | 4 | 0 | Reuses the [shared board sample](health-provider-rtc-0.ndjson.gz) with bit 24 clear at `0x3803c`. This value is synthetic. |

The parent blocks on timer 61 for four simulated seconds. The scheduler selects the priority-120 engine at `0x2247c000`. Its [first lookup](dvi-services.md) returned 138. After [registration](listener-clock.ndjson.gz), the same descriptor now returns handle 210. The native directory record, linked endpoints, reply page and client handle binding are checked. The trace ends after the supervisor return, before any request on that handle. The [next recording](engine-service.md) follows the call and reply. This lookup establishes neither an IP address nor an external connection.

## Timing and reproduction

At counter 69,521,562 the clock is 556,176,197,289 Q32 units. Timer 407 has 88.000 simulated ms remaining and power timer 47 has 311.988 ms remaining. The one-millisecond sampling interval is a modeling choice. Neither timer predicts the first PWM write.

Use the [cold runner](health-retry-clock.md) with `--through-usb-repoll`. Run `python3 -B offline/check_usb_repoll.py` for the [saved trace checks](../../offline/check_usb_repoll.py) and ten negative controls. Run `python3 -B offline/check_fan_deadline.py` for the full timeline.
