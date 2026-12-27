# Host child exchange and PERSTAT timer

The [host parent](host-monitors.md) suspended itself and selected `post_mon`. Its child uses the iLOService reference obtained on handle 206. The provider completes the 268-byte request and reply while the host log task starts its own BLACKBOX exchanges. The post monitor reads the modeled board selector and sleeps on timer 208 for one second of guest time.

## From a client callback to a device wait

The expansion-bus monitor sent an event during the preceding checkpoint. When the provider reposts its receive, the kernel copies 40 bytes and schedules that client at priority 190. The same request record then appears on the IODEXT device queue. Its handle is now 212. The native target `0x221bf340` matches the earlier lookup on 178 and points to driver `0x200efa78`. The emulator verifies the waiting task, queue head, back link, priority and ownership. No synthetic interrupt completes the wait.

The partition 25 parent writes `0x3381103c` at `0x802f002c`, then starts three children including the priority-63 PERSTAT logger. Five resource acquisitions extend its object table within an already backed leaf. The checker verifies the old extent and new slot for each acquisition. Local NetworkService and SNTPService requests execute during this period. They give no evidence of a network connection or an assigned IP address.

## Controlled input comparison

The logger runs from local entry `0x10ac0`. The [stock region inventory](region-catalog.md) locates both of its register addresses in MR80200. The emulator records stores without applying device effects and supplies exactly one 32-bit read at PC `0x10ca4`. The register's physical interpretation and normal value remain unknown.

| Observation | [Zero sample](perstat.ndjson.gz) | [All-ones sample](perstat-high.ndjson.gz) |
| --- | --- | --- |
| First 16-bit store at `0x8020007c` | `0xfbff` | `0xfbff` |
| Read at `0x80200078` | `0` | `0xffffffff` |
| Next 16-bit store at `0x80200078` | `0` | `0xffff` |
| Logger BLACKBOX exchanges | 6 | 7 |
| Scheduled turns | 186 | 188 |
| Recorded events | 2,059 | 2,077 |
| Timer 325 deadline in Q32 units | 555299912291 | 555299912291 |

The recorded streams match through the first store. Only the high sample produces an additional 4,164-byte log transfer and four-byte reply before the timer. Both traces end with the same idle clock delivery. This comparison measures guest behavior under two assumptions. Neither value is a hardware measurement. Equal guest deadlines do not establish equal real execution costs.

## Verification and boundary

The [ordered extension](perstat.diff) uses the existing slot, page, event and transfer checks. The logger's source starts one byte into an aligned word. Only the observed first word load at PC `0x200b3074` receives that exception. The transmitted bytes and recorded length still have to match the descriptor.

```sh
python3 -B offline/check_perstat.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-perstat
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-perstat-high
```

The saved check runs 11 negative controls per sample. Each full command executes its selected sample and checks the other saved recording as a control.

In two exploratory continuations beyond the packaged timer, the scheduler reached `embmedia.elf` in partition 7. At PC `0x14e20`, task `0x227d6000` requested a halfword from local address `0x1f00074`. The descriptor `0x80000ff2` locates the read at `0x80000074`. No value was supplied. The [scheduled media comparison](media-boot.md) continues from the zero PERSTAT sample with two modeled values for this read. Its significance to the power manager remains unknown. Successful power-manager acquisition, publication of `pwrmgr_api`, loaded thermal data and initial continuous PWM dispatch remain open.

## Isolated evidence for the next read

[The media check](../../offline/check_media_selector.py) maps partition 7 from the stock image. It starts at local entry `0x14e08` with a synthetic stack. It supplies one 16-bit read at PC `0x14e20` and executes the test at `0x14e24` and branch at `0x14e28`. No external device runs.

- With `0x0100` and `0xffff`, execution reaches `0x14e2c`, sets the byte at `0x78d48` and places a message pointer on the stack. The message at `0x14fdc` describes AC loss and a USX2065 reset before a self-test. Execution stops before the call at `0x14e54`.
- With `0x0000` and `0xfeff`, execution reaches `0x14e64`, prepares argument 1 and stops before the call at `0x14e68`. A separate single-instruction probe at `0x14e7c` resolves the later minimal-self-test text at `0x15028`. The intervening calls have no assumed result.

This establishes the use of bit 8 by this routine. It does not identify all bits, determine the power history of a real server, prove a reset occurred or show which branch would lead to the power manager. The scheduled comparison records these branches separately.

From the checkout, with the replay Python environment active, run the following command.

```sh
PYTHONPATH=offline/qualification:offline/recovery python3 -B offline/check_media_selector.py .replay-cache/ilo4_277.bin
```

A second isolated entry at `0x234fc` in the same partition reads that halfword at `0x23524`. A write observer sees the instruction at `0x23530` store 1 at `0x7bce8` for both bit-set samples. Both clear samples leave the word untouched. This is a conditional store, so the experiment does not show when that flag clears.

In partition 45, a separate four-instruction check at `0x6bd34` reads a full word from the same **local** address and pairs it with a `SYSBOOT` label. The two partition descriptors reserve the same local range. The observed physical translation belongs to partition 7. The reporting probe supplies a synthetic word and cannot establish the physical identity of the partition 45 mapping.

**Interpretation.** The embedded-media message and conditional store favor a power-loss indication. The [Gen9 UEFI guide, page 88](https://hd.fizyka.umk.pl/~jkob/docs/hpe/hpe-uefi.pdf#page=88) describes Automatic Power-On as a choice of server power state after AC returns. No observed data flow connects that setting or an OS shutdown record to this bit. The source, retention and clearing behavior remain unknown. Neither an unclean host shutdown nor a particular BIOS preference supplies a grounded replay sample.

## Verification record

Separate cold starts reproduced the zero and high traces and the 590 preceding host-monitor events. The extended isolated media probe was run separately against the extracted bundle using the assembled qualification and recovery modules. The scheduled register observer activates only after host suspension. This preserves the earlier read by the same partition 25 parent at PC `0x10f34`, followed by a store at `0x10f44`. Enabling the late observer at boot had caused a premature stop in both trials.
