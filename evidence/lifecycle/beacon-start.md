# ERS wake and beacon notifier selection

The [2,448 events](beacon-start.ndjson.gz) begin with the task selected at the [engine buffer handoff](dvc-buffer.md) and end when the kernel selects `beacon_notifier` at `0x12a8c`. The last local webconfig request has been copied. Its reply is still outstanding.

## The fan timer

The [earlier ERS wait](ers-services.md) used handle 47 in partition 35. Its deadline of 556373817325 Q32 ticks falls between the last two clock readings in the preceding trace. ERS runs and later requests a two-second wait. The separate power manager in partition 20 also uses handle 47. Neither that worker nor the fan runs in this recording.

The runnable peer in partition 40 accounts for all **13 new simulated milliseconds**. In twelve cases the next supervisor call is operation 69 on handle 6. In the eighth case it is operation 90 on handle 182. All thirteen switches select the poller and precede a wait on timer 55. The [chronology check](../../offline/check_fan_deadline.py) follows the same pending fan timer across 41 recordings. At counter 69581562 the remaining intervals are **28.000 ms for fan timer 407** and **251.988 ms for the power manager**.

Only the existing modeled clock deliveries advance time. The extra instruction slices and supervisor calls are execution bounds. The observed activity cannot predict physical latency, service publication or the first PWM command.

## Native behavior observed

- Both ERS and the beacon parent use the same local webconfig endpoint through separate references. The observer checks the paired descriptors, direction, every word store and the complete destination pages. ERS also resolves `hostService` and exchanges 4,360 and 4,364 bytes with it.
- Operation 54 selects the ERS main and trap tasks at priority 128. The hostname task later transfers an endpoint to the event worker. The receiving namespace grows from 412 to 413 records within its existing leaf. The observer checks slot ownership, reciprocal references and the leaf address.
- Three completed ERS reads each match the same 1,292 bytes captured during the [earlier write](ers-storage.md). The third destination is four bytes higher. The comparison happens in memory. The saved trace contains lengths and addresses only for these reads.
- Ten local beacon service pairings each lead to filesystem operations 8, 14, 12 and 9 with a 100-byte read. The parent then obtains 49 distinct physical pages. For every mapping the observer checks the native source and view records, the entire 1 KiB coarse table and the single new descriptor with low bits `0xffe`. Other queue mappings retain their existing `0xff2` checks. The first observed access to each new page is a four-byte write at offset zero from PC `0x17a54c8`.

## Model limits and next dependency

The [Python harness extension](beacon-start.diff) exposes the verified pages using simulated RAM. The access events record first write attempts. They do not validate every later store, cache attribute or hardware effect. The parent can now make up to 1,024 supervisor calls in its turn. It reaches index 418 before switching. No additional clock interrupt or task selection is forced at the former 256-call cutoff.

An exploratory continuation reached a local `secmgr_service` lookup by the notifier. The observer predicted cursor `0xec3c` and observed `0xed24` with four differing bytes. The observer currently recognizes that service for a limited set of clients. Verify the live directory entry in emulated memory, the notifier's namespace and the returned descriptor before accepting a new result. The mismatch alone establishes neither success nor failure of the service. It is outside this checkpoint.

## Reproduction

Run `python3 -B offline/check_beacon_start.py` for the [trace checks](../../offline/check_beacon_start.py) and 14 negative controls. Run `python3 -B offline/check_fan_deadline.py` for the waiting tasks. Use the [cold runner](health-retry-clock.md) with `--through-beacon-start` to repeat the full execution with the stock reference.

A fresh stock replay from startup matched the preceding 550 engine and 553 buffer events, followed by all 2,448 events here. The extracted bundle also passed the metadata checks against that fresh log.
