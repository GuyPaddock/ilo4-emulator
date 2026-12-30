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
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-i2c
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-receive
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-clients
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-queue
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-syslog
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-usb
REPLAY_RTC_BIT24=0 REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-rtc
REPLAY_RTC_BIT24=1 REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-rtc
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-platform
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-reload
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-events
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-event-publication
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-event-delivery
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-event-return
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-network-wait
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-peer-queue
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-eeprom-retry
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-split-retries
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-stack-poll
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-log-open
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-log-queue
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-adr
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-rom-reply
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-stack-naming
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-sntp-start
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-smif-start
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-chif-logging
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-chif-whea
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-smif-transfer
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-interface
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-queue
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-index
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-reply
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-peer
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-second
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-scan
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-peci-start
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-peci-clients
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-peci-wait
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-peci-timeout
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-peci-domains
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-thermal-workers
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-fan-startup
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-fan-retry
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-eeprom-queue
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-eeprom-cycles
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-worker-delays
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-dhcp6-client
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-client-timers
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ers-wait
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-eeprom-return
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-eeprom-sync
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ilo-call
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ilo-endpoint
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ilo-client
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-host-service
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-host-monitors
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-perstat
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-perstat-high
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-media
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-media-set
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-second-log
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-provider-config
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-board-wait
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ip-return
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-host
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-gpio
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-uhci-power
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-delay
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-usb-listener
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-usb-keyboard
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-fan-rearm
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-dvi-services
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-service-post
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-task-monitor
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-media-resume
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-media-resume-alt
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-media-poll-clear
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-media-poll-wait
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-discovery
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ers-storage
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ers-readback
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ers-services
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-console-start
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-console-workers
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-listener-frozen
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-listener-budget
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-listener-clock
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-listener-workers
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-listener-peer
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-busy-frozen
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-busy-tick
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-busy-grid
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-usb-repoll
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-engine-service
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-network-client
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-snmp-log
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-wake
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-wake-high
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-monitor
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-api
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-registration
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-chif-handler
```

The local checkout keeps recurring dependencies in the Git-ignored `.replay-cache/` directory. Use `REPLAY_PYTHON="$PWD/.replay-cache/venv/bin/python"` and `.replay-cache/ilo4_277.bin` there. The original HPE installer `CP046020.scexe` and decoded `app.elf` are retained alongside the image for the separate provenance and lifecycle tests. In the checkout, verify their identities without executing the installer with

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

The tenth command checks the initial EEPROM request, isolated cache loop edges, line predicates, early controller stores, standard clock arithmetic and the [nested transaction](health-provider-i2c.ndjson.gz) while the EEPROM request remains paired. The [short trace](health-provider-i2c.log) separates the continuous transfer and timer observations from the isolated builder and register probes. Both lines high is a synthetic comparison only. The continuous input remains `0x30`. The original logging caller resumes after BLACKBOX completes a separate event exchange. The two clocks have different absolute readings. Neither the one-second I²C wait nor the HEALTH timer has expired at this boundary.

For a fast check of the 235 captured rows (prior boundary plus 234 events) and twelve inconsistent copies, run `python3 -B offline/check_provider_i2c_lifecycle.py`. This does not require firmware or Unicorn. The full command also checks earlier checkpoints on the 1,000 µs schedule and compares the newly executed events with these rows. Four synthetic transfer tests check inner and outer request ownership, descriptors, cursor changes and unrelated writes to the destination page.

The eleventh command follows another 926 application dispatches through the first observed endpoint transfer from partition 43 to the event worker. It checks the SHA-256 of the earlier 161,974 event lines, the [6,611 new events](health-provider-receive.ndjson.gz) and the [wait and instruction slice log](health-provider-receive.log). It also tests queue ownership, stale handles, reciprocal links and the complete source and destination pages on synthetic transfers. Two further HEALTH retries return 138. At the end, the event receiver has a paired sender and the EEPROM read is pending. No service response or EEPROM contents are injected.

The twelfth command verifies the SHA-256 of the preceding 168,585 event lines, then compares [327 more events](health-provider-clients.ndjson.gz) and [receive and dispatch diagnostics](health-provider-clients.log). It follows two event replies, two separate monitor replies and the first event sender’s BLACKBOX delivery. There are still 18 unanswered event requests. The board bytes read by svcsHost are modeled. Neither the EEPROM result nor a successful HEALTH lookup has been supplied.

Run `python3 -B offline/check_provider_clients_trace.py` without firmware or Unicorn to check the client lifecycles against the archived receive records. The full command adds synthetic tests for queue membership, aliases, reference ownership, reply timing and altered traces. The new checkpoint keeps the earlier stopping points available.

The thirteenth command checks the SHA-256 of the first 168,912 event lines, the [next 1,422 events](health-provider-queue.ndjson.gz) and [reply and repost diagnostics](health-provider-queue.log). It uses the same 1,000 µs busy-device sampling grid. The continuation ends at a native semaphore wait with 14 unanswered event calls and three queued filesystem clients. It preserves the outstanding EEPROM transaction and both high-resolution deadlines. The board byte model accepts the observed zero-to-zero UID store only.

For a firmware-free check of the new trace run `python3 -B offline/check_provider_queue_trace.py`. The full replay also runs nine tests covering reference and request reuse, shared pages, blocked senders, log replies and inconsistent traces. These checks depend on the patched emulator sources assembled in the temporary replay directory. No firmware edits are involved.

The fourteenth command replays through the first pending USB interrupt-worker store. It checks the hash of the preceding 170,334 event lines, [101 dispatches](health-provider-syslog.log) and [945 further events](health-provider-syslog.ndjson.gz). The rsyslog service registers its own queue. PJFS completes five replies. The event worker accepts a 40-byte message without an endpoint transfer and the sender subsequently reuses its request. The last clock sample still finds the original EEPROM pair and HEALTH timer pending.

Run `python3 -B offline/check_provider_syslog_trace.py` to check those records without firmware. The full command also runs ten tests and a separate USB instruction slice. The continuous replay stops **before** the first USB register store. The isolated slice records two writes in a simulated page and uses a sentinel for a dynamic handle. It reaches operation 153 without a device read and stops before entering the kernel. Neither run models USB hardware side effects or proves that an interrupt will occur.

The fifteenth command preserves the 171,279 preceding event lines and checks [405 further dispatches](health-provider-usb.log) and [3,621 events](health-provider-usb.ndjson.gz). Run `python3 -B offline/check_provider_usb_trace.py` without firmware or Unicorn to verify the archived continuation. The full command also runs 13 tests and an isolated RTC probe. Four synthetic words check both bit-24 branches and complementary flag updates. The probe stops before logging and supplies no RTC input to the cold replay. The USB worker waits on the native IODUSB driver object. The model observes two writes, supplies a zero-initialized control register and generates no interrupt. HEALTH retries a 199th time and receives 138 again. Its timer is rearmed while the EEPROM transfer remains pending. The replay stops before the RTC event worker reads physical address `0x80200070`.

The last two commands compare two explicit values for the shared register at `0x80200070`. The default is bit 24 clear. Both preserve the previous 174,900 event lines. [Bit clear](health-provider-rtc-0.ndjson.gz) adds 221 events and [bit set](health-provider-rtc-1.ndjson.gz) adds 166. The common endpoint is a status-138 NetworkService lookup by partition 40. Neither run models the register's hardware source.

The [HEALTH trace](health-fan-route.log) records the startup branch, the platform record request and return addresses at every service lookup. Run `python3 -B offline/check_health_route_trace.py` and `python3 -B offline/check_provider_rtc_trace.py` against the extracted archive without firmware or Unicorn. The full commands also execute the stock branch probes in isolation, exercise page translation and input guards, and correlate every captured HEALTH lookup with the cold kernel replies. A saved return PC at `0x15580` establishes the continuation after a pending call. The guest has not reached that synchronization call yet.

The `--through-health-platform` command takes a separate exploratory branch at the first HEALTH resumption after the BMC semaphore lookup. It uses the 1,000 µs clock grid and selector zero. Allow Linux process creation for sequential copy-on-write cases. The [design and assumptions](health-platform-record.md) describe the simulated synchronous calls. The [trace](health-platform-record.ndjson.gz) stores a digest of the 15,907 common events followed by 259 ordered arrays of continuation events. Run `python3 -B offline/check_platform_trace.py` to check the stored observations without firmware. The full command also compares the cold prefix and every event against the archive.

All 256 flag bytes at index 35 led to three successful semaphore allocations. When either bit 2 or 3 was set, HEALTH obtained another resource handle before initialization. The additional PMCI and UEFI continuations are confined to zero flags or a blank record. Even there the fan task has yet to start. The normal service-publication problem remains open.

The platform command also runs a separate stock ARM test of the descriptor read and first UEFI query. Zero and a synthetic nonzero descriptor both lead to the load routine. With an empty query cache, bit 1 of the first flag result skips only the first UEFI query at this decision point. The test stops before the next flag read.

Use `--through-fan-volume` for the [populated branch](fan-volume.md). It runs the original reload cases plus an independent occupied case through event 127 with the locks still held.

Use `--through-volume-events` for the [populated continuation](volume-events.md). It compares the same occupied prefix through the first wait, then follows the provider through event 126 delivery and the queued 128 submission.

Use `--through-volume-wake` for [event 128 receipt](volume-wake.md), 30 platform log replies, SAWBASE and three NetworkService waits on the populated branch.

Use `--through-volume-retries` for [the next 20 network retries](volume-retries.md) with the same occupied table, peer queue registration, EEPROM retry and three STACKVAS callbacks.

Use `--through-volume-stack` to [follow the populated table through STACKVAS selection](volume-stack.md). This checkpoint covers all three log opens and stops during HEALTH wait 70.

Use `--through-volume-naming` for the [paired populated naming paths](volume-naming.md). This mode requires fork support. Only the isolated branch reaches the SNTPService lookup.

Use `--through-volume-sntp` to [follow the populated SNTP exchanges](volume-sntp.md). The naming report and unresolved control must still match. This checkpoint stops before HEALTH consumes its first directory result for `smif_service`.

Use `--through-volume-smif` to [follow HEALTH and CHIF](volume-smif.md) through the caller read, three timer expiries and both modeled board inputs. Neither branch issues the proposed CHIF store.

Use `--through-volume-chif` to [continue the zero CHIF input](volume-chif.md) through service binding. Only the modeled nonzero record offset reaches HEALTH interface construction.

Use `--through-volume-interface` for [both child activations and the GPIO queue](volume-interface.md) on the modeled offset branch. The paired caller at this stop is a different task from HEALTH.

Use `--through-volume-peci` to [follow GPIO through IODPECI](volume-peci.md). The idle clock grid is capped at the original GPIO deadline. Only tagged reads and a zero first byte continue to the simulated device wait.

Use `--through-volume-timeout` for the [first populated PECI timeout](volume-timeout.md). The scheduler delivers the callback with no device completion. The checker follows the earlier iLOEvents reference through its later transfer.

Use `--through-volume-fan` to [follow the populated platform through fan startup](volume-fan.md). The worker writes to seven table records and waits for a power service with semaphore 87 held.

Use `--through-volume-retry` for the [first fan rearm and pending I²C pair](volume-retry.md). Use `--through-volume-i2c` to include [six more retries and the EEPROM reply](volume-i2c.md). Both commands keep the populated records and verify the preceding startup. The power service remains unresolved.

Use `--through-volume-discovery` for the [two populated GPIO schedules](volume-discovery.md). The runner starts twice from the same reference. Only the indexed case supplies tags after BLACKBOX queues behind VRD. Each continuation stops on its own first clock delivery at or beyond five seconds from requeue six. Keep both logs when comparing independently.

Use `--through-volume-return` for the [remaining five attempts](volume-return.md) on the indexed input. The run requires the entire prior indexed recording to match, then compares the continuation through the caller return. The zero control still ends at its original deadline.

Use `--through-volume-service` for [indexed iLOService publication](volume-service.md) and the first two clients. This includes the same poll return, isolated receive tests and a check of the four additional reports. It stops with one request paired and the second receive queued.

Use `--through-health-reload` to exercise the [UEFI scans and event wait](health-reload.md). This separate continuation uses the existing ASM branch as its reference and runs three sequential cases from the BMC checkpoint. It leaves the 256-flag sweep in the platform command. No real storage device or host settings are used. The full run checks the preceding cold event digest, every recorded continuation event and isolated ARM controls. Run `python3 -B offline/check_reload_trace.py` without firmware or Unicorn to verify the [stored cases](health-reload.ndjson.gz) against the platform reference and each other.

For a quick check without firmware or Unicorn, run `python3 -B offline/test_provider_progress.py` from the extracted root. It checks the archived call sites and the first 198 attempts in order, plus synthetic event sequences with incomplete and inconsistent records. The full command also tests lookup replies on nonadjacent synthetic pages. The continuous replay checks the native replies to three cross-page lookups. A separate ARM probe checks the peripheral loop branch on either side of 130,000,000 iterations. The continuous run stays well below that threshold.

Separate probes in a fresh application mapping check the directory and task call sites, both constructor branches with synthetic selectors, and the later service arguments. They supply no successful return values. The ninth command independently observes the native task launch in the cold path. The later service call remains isolated.

Board inputs, initially zeroed configuration SRAM and clock injection are modeled. Outside the sampled waits described above, at a repeated application dispatch in each round or while Idle runs, the emulator supplies the next counter deadline to the native callback. The kernel determines which task runs. The guest exchanges data for `i:/vol0/cfg/ipv6_et0.bin` and `ipv6_et1.bin` inside simulated memory. This establishes neither an IP lease nor the contents of the server’s actual configuration. Hardware timing, successful iLOService publication and cold fan-worker creation remain unverified.

Use `--through-health-events` for the [event retry continuation](health-events.md). The verifier compares the cold prefix digest and all three preceding reload cases with their original traces. It then checks the [new events](health-events.ndjson.gz) and runs seven negative controls. Run `python3 -B offline/check_health_events.py` for the archived checks alone. The same simulated board and empty storage assumptions apply. No endpoint or event reply is supplied to HEALTH.

Use `--through-event-publication` for [service registration during HEALTH’s fifth wait](health-event-publication.md). This continues the same boot through the first paired feeder request and separately exercises the HEALTH event client with synthetic handles. The cold replay supplies no handle to HEALTH.

Use `--through-event-delivery` for the four local replies up to the NVDIMM dispatch. Use `--through-health-event-return` to include the subsequent [HEALTH wake, event transfers and semaphore registration](health-event-return.md). The latter checks both continuations from one cold run.

Use `--through-health-network-wait` to follow [the SAWBASE binding and two NetworkService retries](health-network-wait.md) after event delivery. This also runs the synthetic transfer checks in `offline/check_event_buffers.py`.

Use `--through-health-peer-queue` for [partition 47 service registration and HEALTH network waits through the eighth wait](health-peer-queue.md). This includes the isolated stock ARM store, sizing and retry checks.

Use `--through-health-eeprom-retry` for the [I²C response, cache retry and STACKVAS callbacks](health-eeprom-retry.md) during HEALTH network waits 8–11.

Use `--through-health-split-retries` for [HEALTH service lookups interrupted before the timer starts](health-split-retries.md), through wait 23.

Use `--through-health-stack-poll` for the [STACKVAS five-second startup branch](health-stack-poll.md), then `--through-health-log-open` for [all three native log opens and HEALTH wait 30](health-log-open.md). These modes include isolated ARM branch tests.

Use `--through-health-log-queue` for [the seven log queue registrations and HEALTH wait 35](health-log-queue.md). Use `--through-health-adr` for [the ADR monitor and ROM service transfer](health-adr.md). The latter includes all earlier checkpoints and 32 isolated ARM input cases. Run `python3 -B offline/check_log_queue.py --through-adr` to check the two archived continuations without running the firmware.

Use `--through-health-rom-reply` for [the verified client transfer, STACKVAS wake and HEALTH wait 69](health-rom-reply.md). Run `python3 -B offline/check_rom_trace.py` to check this continuation and nine negative controls using just the archived traces. The full replay also runs the isolated service and ARM tests and compares the earlier checkpoints.

Use `--through-stack-naming` for the [paired control and exploratory NetworkService exchange](stack-naming.md). It compares the original wait-69 trace and a Linux fork with two isolated handler calls through HEALTH’s first SNTPService lookup. Run `python3 -B offline/check_stack_naming_trace.py` for the archived comparison and 16 negative controls. The full replay adds ARM and simulated page-transfer tests.

Use `--through-sntp-start` to follow [SNTP startup and both HEALTH replies](sntp-start.md) through the directory response for `smif_service`. This retains both naming branches and checks another 4,805 events. Run `python3 -B offline/check_sntp_trace.py` for the archived continuation and 18 negative controls. The cold run adds four isolated ARM tests, one mapping check and two synthetic transfer tests.

Use `--through-smif-start` for [HEALTH’s SMIF retry and CHIF’s two board input cases](smif-start.md). It stops before the CHIF device store. Use `--through-chif-logging` to continue the zero-input case with that single write recorded inside the emulator. Both modes retain the previous control and all earlier checkpoint comparisons. For the archived traces alone, run `python3 -B offline/check_smif_trace.py` and `python3 -B offline/check_chif_log.py`.

Use `--through-chif-handler` to follow [CHIF and SMIF startup](chif-handler.md) until the service has registered and posted its first receive. HEALTH is still waiting at this checkpoint. The standalone archived check is `python3 -B offline/check_handler_trace.py`.

Use `--through-chif-whea` to compare the two [WHEA layouts](chif-whea.md) and follow the second HEALTH retry through successful SMIF endpoint acquisition. Only the synthetic offset branch reaches that lookup. Use `python3 -B offline/check_whea_trace.py` for the archived transcript checks.

Use `--through-smif-transfer` to follow [the SMIF queue and HEALTH child creation](smif-transfer.md) from this branch. It stops before the parent sends its object list to the address-space error handler. Use `python3 -B offline/check_smif_transfer_trace.py` to check the archived continuation and 18 negative controls.

Use `--through-health-interface` for [both HEALTH child handoffs, entries, first waits and the queued GPIO request](health-interface.md). Run `python3 -B offline/check_health_interface_trace.py` for the archived evidence and 20 negative controls.

Use `--through-gpio-queue` for [two GPIO snapshots and the intervening BLACKBOX and RTC dispatches](gpio-queue.md). Run `python3 -B offline/check_gpio_queue_trace.py` to check 4,067 archived events and 18 negative controls.

Use `--through-gpio-index` for the [two retry inputs](gpio-index.md) and `--through-gpio-reply` for the exploratory HEALTH byte comparison. Check the archived traces with `python3 -B offline/check_gpio_index_trace.py` and `python3 -B offline/check_gpio_reply_trace.py`.

Use `--through-gpio-peer` for [PMCI service queue registration](gpio-index.md#peer-registration) on the zero-byte continuation. Check the saved run with `python3 -B offline/check_gpio_peer_trace.py`.

Use `--through-gpio-second` for the [second HEALTH reply](gpio-index.md#second-health-reply) and `python3 -B offline/check_gpio_second_trace.py` to check the recorded events.

Use `--through-gpio-scan` for [HEALTH resumption and PECI monitor activation](gpio-index.md#health-resumes-and-activates-the-peci-monitor). Run `python3 -B offline/check_gpio_scan_trace.py` to verify the recording without Unicorn.

Use `--through-peci-start` for [monitor execution and PECI feeder activation](peci-start.md). Verify the saved continuation with `python3 -B offline/check_peci_start_trace.py`.

Use `--through-peci-clients` to stop at the prepared platform request or `--through-peci-wait` for the [first IODPECI wait](peci-clients.md). Check the recordings with `python3 -B offline/check_peci_clients_trace.py` and `python3 -B offline/check_peci_wait_trace.py`.

Use `--through-peci-timeout` for [timer delivery and native cleanup](peci-timeout.md) with no simulated device completion. Check the recording with `python3 -B offline/check_peci_timeout_trace.py`.

Use `--through-peci-domains` for the [second target and CPU activation](peci-domains.md). Check the saved events with `python3 -B offline/check_peci_domains_trace.py`.

Use `--through-thermal-workers` to follow [CPU and DIMM execution](thermal-workers.md) through drive-temperature activation. Use `--through-fan-startup` for [native fan creation and the first lookup timer](fan-startup.md). The saved checks are `python3 -B offline/check_thermal_workers_trace.py` and `python3 -B offline/check_fan_startup_trace.py`.

Use `--through-fan-retry` to follow the [fan timer return and power-manager dependency](fan-retry.md). Run `python3 -B offline/check_fan_retry_trace.py` for the archived checks alone.

Use `--through-eeprom-queue` to follow the [RTC and EEPROM replies during fan retries](eeprom-queue.md). Run `python3 -B offline/check_eeprom_queue_trace.py` to check the saved queue sequence. The same runner checks [messaging task frames and isolated service setup](eeprom-frames.md). Use `python3 -B offline/check_eeprom_frames.py` for the archived frames.

Use `--through-eeprom-cycles` to follow the [next acknowledgement](eeprom-cycles.md) with modeled GPIO index tags. Check the archive with `python3 -B offline/check_eeprom_cycles.py`.

Use `--through-worker-delays` for the [thermal worker waits, RTC callback and later network clients](worker-delays.md). Run `python3 -B offline/check_worker_delays_trace.py` to check the saved continuation.

Use `--through-dhcp6-client` to follow [the local DHCPv6 sends](dhcp6-client.md). Run `python3 -B offline/check_dhcp6_client_trace.py` to check the saved continuation.

Use `--through-client-timers` to follow [the callbacks and the RTC handoff](client-timers.md). Run `python3 -B offline/check_client_timers.py` to check the saved continuation.

Use `--through-ers-wait` to follow [the final EEPROM request](ers-wait.md). Run `python3 -B offline/check_ers_wait.py` to check its recording.

Use `--through-eeprom-return` to follow [the final reply to the original caller](eeprom-return.md). Run `python3 -B offline/check_eeprom_return.py` for the archived checks.

The [service publication and client report](ilo-client.md) covers the next four checkpoints. Use `--through-ilo-client` for the scheduled lookup or stop at sync activation, constructor entry or directory registration with the preceding switches.

Use `--through-host-service` for the [first host exchange and registration](host-service.md). The archived check is `python3 -B offline/check_host_service.py`.

Use `--through-host-monitors` for [monitor startup](host-monitors.md) and the [kernel catalog check](region-catalog.md). The archived monitor check is `python3 -B offline/check_host_monitors.py`.

Use `--through-perstat` and `--through-perstat-high` for the [logger comparison](perstat.md). Check both saved streams with `python3 -B offline/check_perstat.py`.

Use `--through-media` and `--through-media-set` for [scheduled embedded-media startup](media-boot.md) after the zero PERSTAT sample. Check both saved traces with `python3 -B offline/check_media_boot.py`.

The clear branch continues through [log publication](second-log.md) with `--through-second-log` and [configuration readback](provider-config.md) with `--through-provider-config`. The archived checks are `python3 -B offline/check_second_log.py` and `python3 -B offline/check_provider_config.py`. Use `--through-board-wait` for [the device wait](board-wait.md) or `--through-ip-return` for [the returning network client](ip-return.md). Check the recordings with `python3 -B offline/check_board_wait.py` and `python3 -B offline/check_ip_return.py`. Use `--through-power-host` for [host replies](power-host.md) or `--through-power-gpio` to include [GPIO delivery](power-gpio.md). Continue with `--through-uhci-power` for [USB and the second reply](uhci-power.md) or `--through-power-delay` for [the third reply and timer comparison](power-delay.md). Use `--through-usb-listener` for [the next two clock deliveries and USB service calls](usb-listener.md). Use `--through-usb-keyboard` for [asynchronous returns and queue registration](usb-keyboard.md). Use `--through-fan-rearm` for [the next fan retry and DVI attachment](fan-rearm.md). Use `--through-dvi-services` for [DVI directory transfers and the next 44 clock deliveries](dvi-services.md). Use `--through-service-post` for [service publication](service-post.md) and `--through-task-monitor` for [monitor calls and subsequent round trips](task-monitor.md). Compare `--through-media-resume` and `--through-media-resume-alt` for the [scheduled USB diagnostic and the media timer wakeup](media-resume.md). Compare [media samples](media-poll.md) with `--through-media-poll-clear` and `--through-media-poll-wait`. The latter continues with `--through-discovery` for [queue registration](discovery.md) then `--through-ers-storage` for [ERS filesystem traffic](ers-storage.md) and `--through-ers-readback` for [scheduled command 10 and readback](ers-readback.md). Use `--through-ers-services` for the [next nine clock deliveries](ers-services.md). The [console continuation](console-start.md) with `--through-console-start` supplies a zero byte at the pending board read. Use `--through-console-workers` for the [shared comparison and next eleven clock deliveries](console-workers.md). Compare the [runnable listener](listener-clock.md) using `--through-listener-frozen`, `--through-listener-budget` and `--through-listener-clock`. The timed branch continues through the [worker waits](listener-workers.md) with `--through-listener-workers` and the [selected peer](listener-peer.md) with `--through-listener-peer`. Compare the [runnable clock schedules](busy-worker.md) with `--through-busy-frozen`, `--through-busy-tick` or `--through-busy-grid`. Continue only the grid through [USB resampling](usb-repoll.md) with `--through-usb-repoll`. Follow [the engine exchanges](engine-service.md) with `--through-engine-service`. Compare [clock delivery during engine calls](engine-clock.md) with `--through-engine-frozen`, `--through-engine-half` and `--through-engine-grid`. Continue the grid through the [engine buffer handoff](dvc-buffer.md) with `--through-dvc-buffer`. Follow [ERS and the beacon parent](beacon-start.md) with `--through-beacon-start`. Continue through the [next fan retry](beacon-retry.md) with `--through-beacon-retry`. Follow the [partition 44 client](network-client.md) with `--through-network-client`. Follow the [SNMP and log workers](snmp-log.md) with `--through-snmp-log`. Compare the [power wake](power-wake.md) cases with `--through-power-wake` and `--through-power-wake-high`. Continue the zero case through the [IODSES wait](power-monitor.md) with `--through-power-monitor` and [API launch](power-api-trial.md) with `--through-power-api`. Use `--through-power-registration` for [publication](power-registration.md). Use `--trial-fan-sleep` for the [HEALTH power exchange](fan-power-trial.md) and [service trials](health-queue-trial.md). Each report lists its archived checks. Run `python3 -B offline/check_fan_deadline.py` for the remaining simulated interval after timer 407 rearms on the modeled grid.
