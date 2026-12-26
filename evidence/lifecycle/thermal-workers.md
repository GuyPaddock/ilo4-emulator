# CPU dispatch through drive-temperature activation

The [CPU activation checkpoint](peci-domains.md) leaves the CPU worker runnable. The [next 461 events](thermal-workers.ndjson.gz) show it executing while the parent registers additional children. The parent continues on its original stack and each task enters through the scheduler.

| Task | Handle | Priority | Entry | At this boundary |
| --- | --- | --- | --- | --- |
| cpu | 205 | 127 | `0x40538` | Timer 237, one simulated second |
| DIMM temperature mon | 224 | 127 | `0x44ac8` | Timer 238, ten simulated seconds |
| DIMM TSOD bbx | 244 | 126 | `0x46434` | Activated, no first dispatch observed |
| DIMM SPD bbx | 281 | 126 | `0x46570` | Activated, no first dispatch observed |
| millbrook | 89 | 127 | `0x50a00` | Request delivered to ROM service |
| drvtemp | 193 | 127 | `0x4ac14` | Activated at the last event |

## Timing and transfers

The CPU and DIMM workers reach `0x17a532c` with 1,000,000 and 10,000,000 microseconds respectively. At `0x17a5380` the seconds and fractional words match the remaining Q32 interval recorded by the kernel wait. This measures the first requested sleeps only. Eight isolated conversions include a 500,000 microsecond case yielding fractional word `0x7fffffff`. Do not round that observation up to an exact half second.

The DIMM worker requests command 1 from `romchf_service`. The 20-byte request and response use the same two linked objects in opposite directions. The response offers 280 bytes. The receiver declares 52. Thirteen native word stores cover exactly 52 bytes. The kernel writes 52 and then 280 to the descriptor count. The final count alone overstates the copied length. The replay checks the whole receiving page against its original contents, those 52 bytes and the final descriptor count. The older event label `PECI ROM` identifies the shared observer. The task IDs identify the actual clients.

At `0x15798` the parent calls `0x4aec8`. The lookups for `MR802F0` and `MR804F0` lead to single-page mappings at `0x1f03000` and `0x1f07000`. The parent later uses handle 193 for a task after its earlier use as a region reference. The checks resolve the current object and type at each transfer.

With no free handles at the driver task handoff, the kernel extends the namespace from 300 to 304. The observer checks four blank records within an existing leaf, unchanged directory and inline storage, both counts, exact slot addresses, owners and targets. It neither allocates handles nor supplies any successful reply. This covers growth within a leaf only.

## Reproduction

The [ordered diff](thermal-workers.diff) extends the disposable Python emulator. Use the [cold replay prerequisites](health-retry-clock.md). The first command checks saved observations and 18 negative controls. The second also exercises isolated prologues, time conversions and synthetic object-table checks.

```sh
python3 -B offline/check_thermal_workers_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-thermal-workers
```

The [fan startup continuation](fan-startup.md) follows the remaining handoffs and the first fan dispatch.
