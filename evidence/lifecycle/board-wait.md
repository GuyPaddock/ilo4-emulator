# Scheduled device wait and autodet suspension

After [configuration readback](provider-config.md), the next [40 turns](board-wait.ndjson.gz) contain 334 events. The stock scheduler runs three higher-priority children before the partition 25 parent continues.

## Scheduled execution

| Child | Handle | Entry | Operation 153 |
| --- | ---: | --- | --- |
| Reset-VFS sync | 343 | `0x12124` | Semaphore 341 |
| RESET ILO | 348 | `0x12160` | Semaphore 339 |
| rstreq | 353 | `0x12514` | Device reference 358 |

The [observer](../../offline/board_wait.py) checks each activation against its task object, namespace and entry. The [dispatcher extension](board-wait.diff) checks the kernel driver name `IODIOPFAULT` at driver record `0x200f0cb8`, the type-8 target, linked request and priority. The third child enters state 21 and the scheduler returns to the parent. No device completion, interrupt or reset is supplied.

The parent acquires handle 171. Its count goes from one to zero and the owner stays zero. It activates `OEM_service` at priority 127 and posts request 61 against timer 49. The deadline is exactly 120 Q32 seconds ahead of the kernel clock. Posting the request does not advance the clock by 120 seconds.

Partition 26 tries to open `i:/vol0/cfg/linkdet.bin`, requests the directory again, retries the open, issues four command 13 requests, then commands 4 and 9. Task `autodet` calls operation 98 on its own handle 112 and enters state 5. The idle delivery leaves 32.972 simulated ms until the [pending fan deadline](provider-config.md#time-to-the-next-fan-retry). The [next interval](ip-return.md) resumes other workers.

## Register assumptions

| Simulated address | Observed ARM access | Emulator treatment |
| --- | --- | --- |
| `0xc0000002` | Parent reads zero and writes `0x10` | Record the byte store without a device effect |
| `0xd1000010` | Parent reads zero and writes eight | Retain the updated byte in the existing model |
| `0xc00000b4` | Child reads zero and writes `0x8000` | Record the word store and discard it |

The [isolated ARM test](../../offline/check_board_word.py) starts at `0x125f0` and tries zero, bit 15 alone, a mixed word and all ones. Each store equals the input OR bit 15. A stack marker follows the first argument through the wrapper with two zero arguments. Only the scheduled replay establishes the actual device handle. These inputs cannot identify the physical meaning of the bit or establish how hardware would respond.

## Reproduction

Follow the [runner prerequisites](health-retry-clock.md). The [trace checker](../../offline/check_board_wait.py) also rejects eleven altered fields.

```sh
python3 -B offline/check_board_wait.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-board-wait
```

A cold start from a clean extraction matched all 334 events and the preceding configuration trace. The isolated register cases also passed. The final checker was rerun against that fresh log after adding the stack-pointer control.
