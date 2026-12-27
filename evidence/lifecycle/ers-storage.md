# ERS service calls and storage boundary

The [discovery handoff](discovery.md) leads to 108 more scheduled turns and 841 [events](ers-storage.ndjson.gz). The [replay changes](ers-storage.diff) preserve the earlier modeled hardware and filesystem inputs. The recording contains transfer metadata without paths, message data or digests.

## Native calls under modeled inputs

Partition 35 task `0x24f5b000` uses handle 67. Its local slot belongs to its namespace and points to `0x2637e640`, the same endpoint already recorded for SNTPService clients. The observer checks the reciprocal peer and the owner of the actual receive record before recording that binding in the emulator. This verifies a reference in use. The original acquisition of handle 67 was not witnessed here.

Four requests reach `VascomSNTP` on task `0x24785000`. The two request/reply length pairs, 8/548 and 148/148 bytes, repeat in order. The trace includes five further NetworkService exchanges and 19 BLACKBOX deliveries and replies. These are local calls. No clock synchronization with an external host or actual network address is established.

Six PJFS transactions come from partition 31 and eleven from partition 35. The transport can return zero while the file operation reports an error. In particular two command 8 replies for ERS begin with `0xffffffff` and carry 2 in the third word. The three command 13 data lengths are 1292, 2048 and 72 bytes.

For the 2048-byte transfer the original worker receives 1312 bytes on the first page and 736 on the second. At `0x200b2fec` the observer verifies the destination translation and the first part already copied. It compares both resulting pages, including untouched bytes, the pairing and the advanced descriptor cursors. No physical storage is accessed.

## Next dependency

The last turn reaches PJFS command 10 on handle 48, descriptor `0x1fecfc`, with a 20-byte path and zero data and reply capacities. The replay stops before submitting that operation to the kernel. No status is supplied. The next check should follow the original descriptor and handler, determine which filesystem state it consumes and validate the reply before continuing.

There is no further idle delivery in these turns. The last measured gap to timer 407 remains 41.987 simulated ms. This says nothing about physical execution time. Initial fan dispatch remains outstanding.

## Isolated command 10 dispatch

The [ARM probe](../../offline/check_pjfs_command10.py) starts at `0x138e4` in partition 12 with a synthetic worker record. It sets command 10 in a 72-byte header at worker offset 132 and a length field of 20. Actual runtime state, the complete request and the file operation are outside this test.

- A zero context word at offset 20 produces the result words `(-1, -1, 5)`. With the gate open, a negative final header word or one above the initial zero bound produces `(-1, -1, 22)`.
- With the gate open and final word zero, the dispatch table selects `0x13c44`. The wrapper at `0x1dd90` passes mode zero to `0x1db18`. The next call at `0x1db84` receives a pointer to header offset 12 in R3.
- The probe skips that call, supplies R0 zero and sets a synthetic error word. The executed failure path copies 2, 5, 20 and 22 unchanged and translates 21 to 1. It writes three result words at worker offset 204 and leaves the adjacent sentinel unchanged.

These cases establish failure handling only. No result from this probe is injected into cold startup. Before interpreting the pending call, compare the delivered worker header, context and bound against this isolated path.

## Reproduce

Use the [cold runner](health-retry-clock.md) with `--through-ers-storage`. The [checker](../../offline/check_ers_storage.py) compares transfer identities, counts, the split destination and the stopping condition, with nine negative controls.

```sh
python3 -B offline/check_discovery.py
python3 -B offline/check_ers_storage.py
python3 -B offline/check_fan_deadline.py
```

Run the isolated test from a checkout using the command below. In an extracted bundle, use the [reference-source setup](task-monitor.md#reproduce).

```sh
PYTHONPATH=offline/qualification:offline/recovery .replay-cache/venv/bin/python -B offline/check_pjfs_command10.py .replay-cache/ilo4_277.bin
```
