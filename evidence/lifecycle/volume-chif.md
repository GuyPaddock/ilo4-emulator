# Populated HEALTH acquires a SMIF channel

**HEALTH receives a successful reply for channel 16.** The stock parent constructs `eh_intf_servicer` and reaches the pending handoff with the sampled platform table intact. The child is still suspended. This checkpoint does not show the fan task or a PWM command.

## What changed in the schedule

The [continuation](volume-chif.diff) follows only the zero halfword from [the two CHIF inputs](volume-smif.md). CHIF executes the previously pending store against the simulated register. The syslog client completes the pending read and close. The mail and syslog clients wait again on their original semaphores via handles 104 and 102. CHIF's logger makes 16 direct BLACKBOX exchanges, including seven split request headers and two split replies. The handler initializes 32 records and waits on a quiet modeled doorbell.

The daemon registers `smif_service` at directory slot 200. It posts the receive before the fourth HEALTH timeout. Embedded media binds handle 97 and HEALTH binds 100 to the same endpoint through distinct references. The directory reply to HEALTH spans two pages. The counter at registration is 43,274,542 µs and at the fourth timer wake it is 43,280,291 µs. The 5,749 µs difference describes this modeled schedule only.

The ordering matters. In the [empty schedule](chif-whea.md) the zero layout stops before HEALTH binds. Here HEALTH acquires its reference before CHIF selects the record layout. Binding alone does not demonstrate a working service.

## Controlled continuation

Both arms start after the successful lookup. They share the synthetic platform records, modeled naming, volatile storage and device inputs from earlier stages.

| Simulated ASM layout | Observed execution |
| --- | --- |
| Original zero fields | Media submits a direct request and HEALTH queues behind it. The first unmapped record load at `0x1c2000` stops execution before a reply. |
| Offset `0x7000` in 32 KiB of modeled SRAM, length field still zero | CHIF initializes four CPER records. The service processes command 2 for media and HEALTH, selects channels 18 and 16, and registers both queues. Each 3,148-byte request crosses the receive pages in pieces of 2,932 and 216 bytes. Both clients resume with 392-byte replies. |

The second layout is an exploratory input. No physical SRAM layout has been inferred. The [empty-table transfer](smif-transfer.md) includes a third SMIF client. In this schedule media instead has a BLACKBOX request outstanding when HEALTH resumes. The stop is before operation 152 on handle 46 for the suspended child at `0x2a480`.

At registration, timer wake, binding and child handoff the 16 KiB digest, offsets, count and register fields match the [release sample](volume-events.md). Six records carry captured assignments 16–21. The seventh has a synthetic zero field. These are snapshots. They do not establish continuous immutability or seven usable fans. The [next checkpoint](volume-interface.md) follows both interface children and the GPIO request on this same schedule.

## Reproduction

The [recording](volume-chif.ndjson.gz) has 661 logging and 1,256 handler observations, then 100 and 317 for the two layout branches. It retains only lengths for xeplat message data. The [checker](../../offline/check_volume_chif.py) verifies the order, cross-task identities, memory mappings and table samples and rejects 29 independent mutations. The second command needs the [pinned inputs](health-retry-clock.md) and fork support.

```sh
python3 -B offline/check_volume_chif.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-chif
```
