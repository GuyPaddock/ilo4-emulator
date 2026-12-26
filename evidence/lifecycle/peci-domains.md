# HEALTH activates the CPU worker after two PECI timeouts

The [recording](peci-domains.ndjson.gz) starts after [the first timeout](peci-timeout.md). The second package operation targets a different domain. With neither device request completed, HEALTH finishes the domain scan and activates the CPU worker. The last event shows a runnable task. It does not show the first instruction of that worker, fan creation or PWM dispatch.

## Native execution under the replay inputs

The wake-on-PECI routine at `0x4061c` walks 16 records of 16 bytes at `0xd8ee0`. A zero halfword at offset 4 or 2 skips the package call. For an eligible record the low byte of the halfword at offset 2 supplies the target. At `0x40670` the caller passes package index 5, parameter 1, length 4 and value 1. Four isolated table trials vary the gates and targets. Separate packet-builder trials stop before device access. These tests isolate the selection and encoding rules. They cannot establish physical processor presence.

| Record | Target | Packet tail | Return at `0x40674` |
| --- | --- | --- | --- |
| 0 | `0x30` | `0x42` | 5 |
| 1 | `0x31` | `0x1f` | 5 |
| 2–15 | Both halfwords zero | No call | Skipped |

The first timeout's local result was 4. The caller sees 5. The next ten bytes are `a5 00 05 01 00 01 00 00 00 1f` and the control word is `0x010a3101`. The second half-second timer uses the original device and timer objects with alias 193 after alias 191 was freed. The callback stack retains its physical backing despite a change of virtual prefix. The replay keeps the event offset for each timeout separate from the interface method that begins a child exchange.

Three CHIF client attachments change separate shared pages at offset 24 from 1 to 2. The handler receives status 9 from operation 59 on handle 342 and blocks. The initial CHIF task resumes and suspends itself. The meaning of status 9 remains unresolved. The trace also records two busy TM_SVC lookups.

The HEALTH parent then prepares the `cpu` task, exchanges the creation message with the handler and activates handle 205 at priority 127. The registered entry is `0x40538` and the stack bounds are `0xe000` and `0xeec4`.

## Limits and reproduction

This exploratory branch inherits the synthetic GPIO input and models a latch transition from 0 to 128 at `0xd1000004`. It supplies no successful PECI completion. Simulated deadlines do not measure hardware latency. The [next checkpoint](thermal-workers.md) checks actual CPU worker dispatch and the subsequent child registrations.

Run from the checkout or the extracted post-publication bundle. The first command checks 4,169 recorded events and rejects 20 altered traces. The second uses the [cold replay inputs](health-retry-clock.md) and [ordered emulator diff](peci-domains.diff).

```sh
python3 -B offline/check_peci_domains_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-peci-domains
```
