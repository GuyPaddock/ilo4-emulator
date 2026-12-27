# USB listener and the pending fan timer

**The next fan retry is still 24.966 simulated milliseconds away.** The [recording](usb-listener.ndjson.gz) starts at the task selected when the [power manager sleeps](power-delay.md). It adds 115 scheduler turns and 1,258 events. The final switch returns to the USB listener after its second NetworkService reply. The replay has yet to observe another fan dispatch, publication of `pwrmgr_api` or a first PWM write.

## Which events advance time?

The scheduler processes queued GPIO and host replies and partition 19's configuration requests. Four command 13 transfers cross a receiver page after 1,312 bytes. The remaining portions are 736 bytes three times and 328 bytes once. The [extension](usb-listener.diff) checks the copy instruction and payload split against the existing destination-page model.

In partition 12, `report_diags` obtains iLOService handle 96 and receives status 138 for `BB_VCOM_MSG_Q`. It exchanges 268 bytes in each direction with the service and suspends on task handle 87. This is a different object from HEALTH's semaphore 87.

The two recorded idle clock deliveries reach Q32 values 555368696192 and 555372991160. The second advances the counter by 1,000 microseconds under the modeled grid. The fan timer deadline stays at 555480219314. Subtracting the last delivery leaves 107228154 Q32 units. This measures the gap at the last delivered clock, independent of how many other tasks run. It does not predict elapsed wall time or guarantee the scheduler will run the fan at expiry.

## USB execution and modeled inputs

The [register model](../../offline/usb_listener.py) admits only the observed halfword sequence on the CD-ROM page backed by device address `0xc0010000`. It supplies zero at offsets `0x332` and `0x92`, then discards a zero store to `0x92`. These are synthetic inputs. Hardware side effects and device readiness remain unknown.

The CD-ROM and floppy workers block through references 277 and 302. The observer checks the reference owner, semaphore count, queue head and wait node. In between, the parent activates `USB FLOPPY EP0` through handle 243 at priority 135. The listener submits six filesystem requests involving the configuration directory and `usbvms.bin`. All storage activity is confined to simulated memory.

Two native lookups grow the USB object table from 305 to 306 entries for `IODNETCFG`, then to 307 for `NetworkService`. The harness checks the existing leaf, next free slot and new count. The latter reply reaches the next page at local address `0x21800c`. Reference 307 points to the existing service endpoint. Two 860-byte requests and matching replies use reciprocal records. The second reply lands at `0x218118`. These are internal IPC exchanges. They establish neither an assigned IP address nor a working external network.

The [keyboard queue continuation](usb-keyboard.md) records the next eight clock deliveries. The deadline command below follows the latest trace. The listener checker stops at the second NetworkService reply.

## Reproduction

Use [the cold replay](health-retry-clock.md) with `--through-usb-listener`. The [checker](../../offline/check_usb_listener.py) compares the full event sequence and rejects nine individual mutations. To inspect only the recordings, run

```sh
python3 -B offline/check_power_delay.py
python3 -B offline/check_usb_listener.py
python3 -B offline/check_fan_deadline.py
```
