# Console startup and the first shared-window read

The [continuation](console-start.diff) starts at the [pending partition 27 byte](ers-services.md). Its [439 events](console-start.ndjson.gz) use one new synthetic input. They end before the first byte is returned from the text console's shared window.

## Modeled board byte

The replay supplies zero at physical `0xc00000af`. ARM code reads one byte at `0x1222c`, masks it with `0xf7` and stores the result at `0x12234`. The observer accepts this sequence once and records the attributed store. Neither the hardware's initial value nor any device side effects have been established.

The [isolated ARM test](../../offline/check_console_byte.py) runs the clear helper at `0x1221c` and the neighboring set helper at `0x121fc` on every possible byte. Each changes only bit 3. Only the clear helper was observed in this scheduled turn. A separate exploratory run from the same earlier emulator state supplied `0xff` and observed `0xf7`. The other 437 recorded events matched. This comparison covers the selected event fields and does not imply identical memory or hardware behavior.

## Scheduled execution

- The parent acquires handle 111 for `SerialDev0`. The object is a root device with driver record `0x201296e4`. The emulator compares the name, owner, returned reference and descriptor page. A separate listener lookup returns 138 and its caller arms a one-second wait.
- Ten PJFS requests complete, including a six-byte reply at local `0xd3704`. An eleventh command 18 header reaches the worker. Its reply remains outstanding.
- Four more startup notices reach the address-space handler. The scheduler selects five peers, including `textcons` and `textcons_power_monitor`. Scheduling does not establish a working external console.
- The text console acquires handles 188, 208 and 214 for `MRVIDEORAM`, `MRSHMW` and `MR800EF`. The [region comparison](region-catalog.md) distinguishes static and runtime ranges.
- The power monitor passes an object reference to the local event service. The replay checks the paired records and send. A later reply is outside the recording. The live logs listener receives three references to the [registered queue](health-log-queue.md). The observer checks the directory, previously free slots 215–217, object classes, reply page and final cursor. It does not read log contents.

## Next dependency

At PC `0x17b2794`, task `0x24250000` requests one byte at local `0x10c000`. The page entry is `0x67fe2ff2`, within the runtime shared window. The kernel harness in `check_kernel_network_boot.py` maps the range beginning at `0x67fe0000` to simulated RAM starting at `0x27fe0000`. That makes `0x27fe2000` the expected backing page. The [earlier CHIF accesses](smif-start.md) cover different offsets. The [next checkpoint](console-workers.md) verifies the original reference, current mapped object, page ownership and live alias in that turn. The mapping alone cannot establish host-produced data.

No idle clock delivery intervenes. The last measured interval to fan retry remains 33.986 simulated ms. The fan still awaits the power manager.

## Reproduce

Use the [cold runner](health-retry-clock.md) with `--through-console-start`. It also runs the isolated test. The [recording checker](../../offline/check_console_start.py) includes eleven negative controls.

```sh
python3 -B offline/check_ers_services.py
python3 -B offline/check_console_start.py
python3 -B offline/check_fan_deadline.py
```
