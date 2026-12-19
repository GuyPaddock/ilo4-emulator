# HEALTH cold retry replay

Use Linux, Bash, GNU patch, tar, gzip, coreutils and a Python environment with Unicorn 2.1.4. The verified run used Python 3.13. From the extracted archive root run

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-stackvas
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-vfs
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-deferred-log
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-idle-clock
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-third-directory
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-third-directory-500us
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-directories
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-tasks
```

The local HoloShed checkout keeps recurring dependencies in the Git-ignored `.replay-cache/` directory. Use `REPLAY_PYTHON="$PWD/.replay-cache/venv/bin/python"` and `.replay-cache/ilo4_277.bin` there. The original HPE installer `CP046020.scexe` and decoded `app.elf` are retained alongside the image for the separate provenance and lifecycle tests. In the checkout, verify their identities without executing the installer with

```sh
.replay-cache/venv/bin/python -B offline/recovery/firmware_integrity.py verify-reference \
    .replay-cache/CP046020.scexe .replay-cache/ilo4_277.bin .replay-cache/app.elf \
    | diff -u evidence/ilo277-boot-baseline.json -
```

The standalone archive excludes the cache. Supply stock CP046020 separately. The verifier checks its SHA-256 before running. It reconstructs the exploratory emulator from the bundled source and ordered diffs in a temporary directory. The firmware input stays read-only. The run needs no host network connection or live iLO access.

The verifier compares the 32 HEALTH message exchanges, both device-readings registrations and lookups, and the ordered retry trace. It independently checks the kernel event stream for timer waits, lookup results and the final task switch. The first HEALTH lookup and six retries return 138. The seventh wait is pending when the PJFS worker switches to STACKVAS after posting handle 78.

The second command replays the same startup from scratch and checks the first command’s trace as a prefix. It follows STACKVAS through eight PJFS replies and delivery of a ninth request. The last 72-byte header crosses a page boundary after four bytes. The emulator checks the guest mappings, paired request records, descriptor positions and page contents across task switches. The kernel event stream must show nine completed HEALTH retries, a tenth wait and eleven provider lookups. All ten HEALTH and eleven provider lookups still return 138.

The third command checks both previous traces as prefixes and follows the provider’s first VFS timeout into the next lookup cycle. It checks the initial attempt, 32 timer waits, 32 further attempts, return value 209, two completed PJFS exchanges and the new timer wait. The scripted endpoint is the first blocked wait of that second cycle. The verifier checks the stock kernel’s lookup results. An independent two-instruction probe at each of six directory call sites checks the arguments and return addresses in a fresh partition mapping. That checkpoint reaches only the first two.

The fourth command runs a synthetic split-page test with eleven mutations, then checks the previous checkpoints and the next 84 native task switches. At the HEALTH deadline, the provider still has 53,687,092 Q32 units left on timer 49. The additional HEALTH and provider lookups both return 138. The kernel pairs a VRD request before scheduling the ROM daemon, completes the transfer as it selects BLACKBOX, and schedules the sender after the reply. The emulator checks request ownership, five page translations, all 4,164 bytes, both descriptor cursors, a four-byte reply and the released sender. The endpoint is the switch back to VRD. Expect 34 HEALTH lookups and 35 provider VFS lookups in total.

The fifth command follows HEALTH through 62 retries. It checks the provider’s second VFS cycle down to two remaining intervals, including synchronous replies, and checks timer expiration when the scheduler enters Idle. The verifier tracks nine more deferred messages, the GPIO request and four subsequent service transfers. The stop is the first dispatch of partition 6 after the 276-byte request, before servicing the device. The GPIO register model continues to return zero. The guest retries every 50 ms under this input. Neither the board’s GPIO contents nor completion of this request have been established.

The sixth and seventh commands run the same stock startup through 66 HEALTH retries and the third directory, `i:/vol0/kerberos`. They include all five earlier checkpoints. The provider times out for the second time, with status 209, completes PJFS commands 6 and 4 and arms timer 49 again. The verifier checks six same-task restarts separately from real switches. It also records a 280-byte service reply against a descriptor field of 276. The meaning of that mismatch is unresolved.

Both schedules model the device as busy after its setup reads. Writes go only to the emulator trace. The worker requests a Q32 delay of 4,294 on handle 55 at each poll. At poll index 51 and later, when this worker blocks into Idle, the emulator delivers an interrupt after at most 1,000 or 500 simulated microseconds, capped at the HEALTH deadline rounded up to the next microsecond. Other deadlines can expire together. Expect 439 or 799 polls respectively. Both schedules reach the same service wait. Neither establishes hardware timing. The [compact trace](health-third-directory.log) comes from the 1,000 µs run. Both runs check the common branch and restart sequence and their own event counts.

The eighth command uses the 1,000 µs clock model for [all six directory calls](health-provider-directories.log). It checks the earlier 66-retry checkpoint within the same execution. Each directory has two PJFS replies, 33 VFS attempts, 32 sleep requests and a helper return of 209. The provider returns to `0x110a4` and enters `0x1f10c` with LR `0x110a8`. There are 10,859 native task switches, 196 HEALTH retries and 17,171 busy polls. The 38 additional PJFS reporter lookups are counted separately. No successful VFS connection or device completion is assumed. The command allows 720 seconds of host time for the cold replay.

The ninth command also tests PJFS reply ownership on synthetic pages. It accepts the original client copy and the observed 68-byte worker copy with mutual request links. It rejects an unrelated copier, unpaired worker, wrong command, wrong size, resumed worker or changed page. The cold replay continues through [provider task activation and an outstanding I²C request](health-provider-tasks.log). It checks the previous 160,718 JSON events by SHA-256 before checking 12 activations, 11 initial dispatches, five event callbacks and the 1,116-byte transfer. It stops on the first observed wait by `LicenseTicker` on timer 192. The client and I²C worker are still paired. The model samples the simulated board, discards device writes and supplies no I²C acknowledgement. Timer 47 requests a one-second wait. Its expiry, service publication and HEALTH fan startup have yet to be observed. With Unicorn installed, run `python3 -B offline/check_provider_lifecycle.py` to check the [1,023 events from the original handoff through the tick wait](health-provider-tasks.ndjson.gz), 14 individually altered copies, and synthetic task and queue cases without a firmware input. The cold replay also compares every event in that interval against the fixture.

For a quick check without firmware or Unicorn, run `python3 -B offline/test_provider_progress.py` from the extracted root. It checks the archived call sites and all 198 attempts in order, plus synthetic event sequences with incomplete and inconsistent records. The full command also tests lookup replies on nonadjacent synthetic pages. The continuous replay checks the native replies to three cross-page lookups. A separate ARM probe checks the peripheral loop branch on either side of 130,000,000 iterations. The continuous run stays well below that threshold.

Separate probes in a fresh application mapping check the directory and task call sites, both constructor branches with synthetic selectors, and the later service arguments. They supply no successful return values. The ninth command independently observes the native task launch in the cold path. The later service call remains isolated.

Board inputs, initially zeroed configuration SRAM and clock injection are modeled. Outside the sampled waits described above, at a repeated application dispatch in each round or while Idle runs, the emulator supplies the next counter deadline to the native callback. The kernel determines which task runs. The guest exchanges data for `i:/vol0/cfg/ipv6_et0.bin` and `ipv6_et1.bin` inside simulated memory. This establishes neither an IP lease nor the contents of HoloShed’s actual configuration. Hardware timing, successful iLOService publication and cold fan-worker creation remain unverified.
