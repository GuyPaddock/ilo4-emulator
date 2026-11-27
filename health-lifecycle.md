# HEALTH application emulation, stock CP046020

## Startup boundary

The startup probe joins all 64 HEALTH region descriptors to their backing information. It maps the 17 segment-backed entries at their partition-local addresses, including five RX segments. It loads file bytes, zero-fills the remainder and leaves the 47 entries without segment backing inaccessible. The RW model strips execute permission from data. This is a single-address-space experiment. Cross-partition alias coherence and effective kernel permissions remain unverified.

The probe starts at the ARM entry stub at the beginning of HEALTH text with zero launch arguments and a synthetic 8 KiB stack. Its identification as the point selected by the kernel has not been independently verified. After 55,386 instruction-hook events it reaches the INTEGRITY wrapper with interrupt 2, R0=4, R1=30 and continuation PC 0x1780a70. The correct result, object ownership, startup arguments and subsequent initialization are unresolved. No child creation was observed on this route. Boot, authentication, flash and recovery do not execute.

## Persistent worker result

The independent worker fixture ran 25 scan/fan/report cycles in one Unicorn instance. The fan enters the real worker once, saves its context at each modeled sleep, then executes the stock loop-back and next pass. Each pass issues six writes through the stock dispatcher. The report body reads the three rear command caches on its own stack. The scan body executes between passes and retains its scan count, fan health and fault state. The worker fixture uses the established relocated test mapping and synthetic platform records. Its memory layout is separate from the startup probe.

Virtual time follows the capture timestamps over 301 seconds. At each timestamp the schedule is scan, fan, then report. The fixture supplies a ready scan and a report request each time. It invokes those bodies directly. The fan resumes after the sleep call. Real wake times, task priorities under contention, kernel task creation, report transport and continuous scan/receive-loop execution remain unqualified. The scenario clock describes observation times. It cannot measure native pass frequency or predict a five-second hold.

Two post-acquisition PCI temperature fields feed their captured linear segments and per-channel group weights. The six register descriptors come from the archived platform diagnostic. PWM observations are withheld from selection. The other thermal inputs, particularly CPU 2 PECI, are absent. The fixture models an unavailable notification transport and uses the existing scan service substitutes for acquisition, logging, publication and successful semaphore calls. Physical register acknowledgments, tachometer response and airflow are outside the model.

| Channel | Exact issued PWM matches / 25 |
|---|---:|
| 1 | 16 |
| 2 | 25 |
| 3 | 24 |
| 4, 5, 6 | 24 each |

137 of 150 observations match. All 75 rear cache reports agree with the corresponding simulated register writes. The largest mismatch count is on fan 1, which has known winners outside the two modeled zones. Sensor acquisition and PWM reports also have sampling skew. These data cannot attribute each mismatch individually. The separate one-second PWM capture brackets transitions in a different session and supplies no synchronized temperature series for this comparison.

In the injected fault run the second scan asserts blowout. All six channels issue 160, and the rear report returns 160 for each. The third scan clears the fault and the rear commands return to 110. These are simulated fault events. The recorded HoloShed PWM values remain the ordinary-run oracle.

## Reproduction

Extract the lifecycle bundle and run the following with Unicorn 2.1.4 installed in the selected interpreter. Supply the pinned stock ELF separately.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-lifecycle.sh /path/to/app.elf
```

For detailed traces, run the CLI directly.

```sh
python -B offline/qualification/health_lifecycle.py workers --elf /path/to/app.elf --out /tmp/health-observation --trace peripheral branch stack
```

Select startup or workers, optionally adding --fault for the latter. Each event contains virtual milliseconds, task, event type and numeric operands. Instruction and basic-block events record address and size. Consecutive blocks within continuous execution expose taken edges. Stack events give PC and SP. Memory events give PC, access kind, address, width and Unicorn's write-value argument, which has no read-value meaning. Peripheral events give physical fan number and raw commanded PWM. Full instruction and memory streams can be large. The default records the summary alone with an empty event stream.

## Preserved allocation finding

The bounded stock inventory established zero reclaimable bytes. Blade capability strings belong to shared initialization, Moonshot diagnostics belong to a rejection path, and the three SL chassis client spans of 180, 180 and 328 bytes lack proven exclusive entry and ownership. Drive-enclosure diagnostics and alternate or auxiliary fan handling also retain callers or exceptional uses. Trace coverage supplies no ownership evidence. The tested hold policy stays separate from these stock runs.
