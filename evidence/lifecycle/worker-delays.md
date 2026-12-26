# Thermal workers after the first long DIMM wait

The [previous poll](eeprom-cycles.md) ended with six attempts remaining. The [next 43,550 events](worker-delays.ndjson.gz) cover about 5.096 simulated seconds. They show the DIMM worker executing a short sleep between long waits while the fan continues its native service retries. The fan still has no populated thermal records or cold PWM output.

## Native execution

The [checker](../../offline/check_worker_delays_trace.py) joins the workers to the [original registrations](thermal-workers.md). Each scheduled sleep has a matching stack argument, successful timer arm, task switch and remaining time on that worker's timer. The CPU executes its one-second call five more times. The DIMM worker requests 1 ms on timer 238, resumes after intervening tasks, reads the modeled selector and requests 10 seconds again. The two requests use the same stack location. The 1 ms request does not establish a 1 ms sampling period.

| Worker and timer | Return address | Requested time | Seconds and fractional ticks | Scheduled calls in this continuation |
| --- | --- | ---: | --- | ---: |
| CPU 237 | `0x4056c` | 1 s | 1, 0 | 5 |
| CPU 237 | `0x4060c` | 50 µs | 0, 214748 | 0 |
| DIMM 238 | `0x44aec` | 10 s | 10, 0 | 1 |
| DIMM 238 | `0x44af4` | 1 ms | 0, 4294967 | 1 |

The [isolated ARM test](../../offline/check_worker_delays.py) starts at argument setup for each site. It supplies a stack and current-task record for the observer. The stock conversion writes whole seconds and a fraction in units of 2⁻³² s. The test stops at the call out of that routine. Only the continuous trace demonstrates kernel scheduling. In particular, the 50 µs case remains isolated.

The shared I²C worker replies to the RTC client and the messaging task with status 29. The same messaging stack reaches the fifth remaining poll about 3.027 simulated seconds after queuing the sixth. The fan and its parent each receive 138 for `pwrmgr_api` 24 times before this boundary and 17 times afterwards. The corresponding `hostService` and `iLOService` lookups also return 138. At each observed turn boundary the fan owns semaphore 87. Its 41 waits on timer 407 each request 125 ms.

## Other scheduled tasks

* Partition 4 task `0x225a5000` switches out in state 21 on operation 150 with semaphore 64 held by `0x225a2000`. Timer 96 is linked to record 95. At callback dispatch the timer link has cleared and the semaphore still points at the original wait node. The kernel writes 76 bytes at local address `0x2b34`, with dispatch SP `0x2b30`. The saved SP and PC are `0x2b80` and `0x1780a28`. The observer compares the saved register block and checks that the rest of the page is unchanged. This callback enters `0x17a3f04` on a direct switch from partition 6. The RTC task then issues a 60-byte reply. The trace does not establish a general operation 150 contract.
* The HEALTH child `encrypt_bmic` uses its own handle 308 with operation 55 and enters state four. Partition 3 task `0x2256b000` uses handle 68 with operation 98 and enters state five. The observer verifies each task object and records its state without manufacturing a return.
* Three clients complete 12 internal NetworkService exchanges. The partition 3 client uses handle 79 before the observer processes its successful lookup at the end of the same turn. Both observations must identify the same endpoint. The run ends on dispatch back to this client after its fourth reply. This traffic stays inside emulated memory.

## Limits and next dependency

The [ordered harness changes](worker-delays.diff) reuse the zero selector at physical address `0x80200070` for the DIMM and millbrook workers. The busy peripheral, GPIO tags, board data and clock samples remain modeled. All elapsed times refer to that scenario. No temperature measurement, physical fan timing or acoustic outcome follows from these waits.

A separate exploratory continuation stopped on an unmodeled read at kernel PC `0x200b3018` during partition 3 task `0x2256e000`'s handle 80 operation 152. The current task had changed to `0x27ffa000`. The next step is to verify the sender and receiver, byte range and address-space ownership before exposing that page. No completion of that operation is included here.

## Reproduction

Use the [pinned inputs and assembly instructions](health-retry-clock.md). The first command checks the recording and 15 negative controls. The second also executes all four isolated callers and runs the continuous startup chain.

```sh
python3 -B offline/check_worker_delays_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-worker-delays
```
