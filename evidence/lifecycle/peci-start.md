# HEALTH dispatches the PECI monitor and activates its feeder

The [GPIO scan](gpio-index.md#health-resumes-and-activates-the-peci-monitor) ends with the monitor runnable. The [next recording](peci-start.ndjson.gz) follows five task switches in partition 8. It ends with the parent still running and a second child ready. Neither the feeder's first instruction nor fan-worker creation is part of this recording.

## What executed

1. The HEALTH parent obtains handle 165 for `IODPECI`. The earlier checker expected an absent resource. The corrected checker follows the returned reference to a type-8 device owned by the root task, verifies driver `0x200f3728` and checks its length and terminated name. It checks the nested reply cursor and page contents. The checker does not supply the handle.
2. The scheduler selects the monitor created in the preceding checkpoint. Its first instruction at HEALTH address `0x2e4dc` uses the recorded child stack. The stack pointer drops by 20 bytes before the call to `0x866a8` with link `0x2e4f8`. The monitor obtains handle 166 for `romchf_service` and yields to the parent.
3. The parent accesses the simulated board and PECI registers below. It prepares `PECI bb feeder` with handle 171, entry `0x2f3d0` and one stack page. The address-space handler receives four references of kinds 6, 1, 2 and 2 and returns a reply containing `FREE`.
4. The monitor resumes. At `0x18818bc`, the service name still identifies the ROM lookup and R0 is zero. The subsequent lookup for `BB_VCOM_MSG_Q` returns 138. The parent resumes and operation 54 succeeds for the feeder, moving it from state 4 to state 0 at priority 127.

## Modeled inputs

| HEALTH PC | Physical address | Access | Value |
| --- | --- | --- | --- |
| `0x2e6e0` | `0xc00000a0` | Read existing synthetic board word | `0` |
| `0x2e6f8` | `0x80000408` | Stock 32-bit store | `0x3d090010` |
| `0x2e704` | `0x8000040c` | Stock 32-bit store | `0x80` |
| `0x2e8f4` | `0x80000408` | Read back the first store | `0x3d090010` |

The emulator checks the page descriptors and restricts the model to these accesses. Local readback assumes no intervening hardware change. No PECI bus transaction, CPU temperature or physical register behavior has been verified. This exploratory branch inherits the earlier synthetic GPIO inputs.

## Reproduction and next dependency

Run `python3 -B offline/check_peci_start_trace.py` from the repository root to check 92 saved events against the preceding monitor identity and reject 17 altered copies. For fresh ARM execution use [the cold replay](health-retry-clock.md) with `--through-peci-start`.

A separate exploratory continuation encountered a HEALTH request for `i:/vol0/cfg` through the PJFS worker. Follow that transfer and the feeder's first dispatch next. The checkpoint makes no assumption about the directory contents or the result of the request.
