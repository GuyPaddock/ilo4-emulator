# Reproducing HEALTH startup checkpoints

This directory preserves how far the stock ARM code ran, what the emulator supplied and how to repeat each experiment. Start with the [retry clock guide](health-retry-clock.md) for the sequence of runs.

## Why keep the .diff files?

These files are inputs to the replay. They describe incremental changes to the Python emulator under `offline/qualification/`. They leave firmware bytes untouched.

For the GPIO, PECI and fan startup runs, [verify-health-retry-clock.sh](../../offline/verify-health-retry-clock.sh) extracts a baseline source tree into a temporary directory, copies the selected helpers and applies the required diffs in order with zero fuzz. The chosen checkpoint determines which changes are needed. Sorting the filenames or applying them to the current checkout can give the wrong starting state.

## Follow one request

| Checkpoint | What the trace shows |
| --- | --- |
| [HEALTH interface](health-interface.md) | HEALTH queues a GPIO request. |
| [GPIO queue](gpio-queue.md) | [Queue trace](gpio-queue.ndjson.gz) shows VRD paired with GPIO while five callers wait. |
| [Indexed read](gpio-index.md) | [Index comparison](gpio-index.ndjson) contrasts all-zero reads with a synthetic sequence that lets the queue advance. |
| [First HEALTH reply](gpio-index.md#healths-byte-read) | [Reply trace](gpio-reply.ndjson.gz) follows three synthetic inputs through delivery of HEALTH's second request. This comparison stops before the handler runs. |
| [Peer registration](gpio-index.md#peer-registration) | [PMCI trace](gpio-peer.ndjson.gz) follows the zero-byte branch through the switch to the device task. |
| [Second HEALTH reply](gpio-index.md#second-health-reply) | [Second trace](gpio-second.ndjson.gz) checks PMCI handoffs and the GPIO response that makes HEALTH runnable. |
| [Remaining scan](gpio-index.md#health-resumes-and-activates-the-peci-monitor) | [Scan trace](gpio-scan.ndjson.gz) follows the caller's byte loads and the PECI monitor handoff. |
| [PECI startup](peci-start.md) | [Monitor and feeder trace](peci-start.ndjson.gz) checks monitor execution, modeled register access and feeder activation. |
| [PECI clients](peci-clients.md) | [Client trace](peci-clients.ndjson.gz) follows the monitor retry, feeder execution and parent filesystem requests. |
| [Device wait](peci-clients.md#platform-name-and-device-wait) | [Wait trace](peci-wait.ndjson.gz) follows the model-name copy and timer and device queues. |
| [PECI timeout](peci-timeout.md) | [Timeout trace](peci-timeout.ndjson.gz) follows the kernel callback through device cancellation and priority restoration. |
| [PECI domains](peci-domains.md) | [Domain trace](peci-domains.ndjson.gz) follows a second target through timeout and CPU activation. |
| [Thermal workers](thermal-workers.md) | [Worker trace](thermal-workers.ndjson.gz) follows CPU and DIMM sleeps, ROM stores and drive-temperature activation. |
| [Fan startup](fan-startup.md) | [Fan trace](fan-startup.ndjson.gz) connects [semaphore publication](fan-publication.log) to fan ownership, empty record counts and the first lookup retry. |
| [Fan retry](fan-retry.md) | [Continuation](fan-retry.ndjson.gz) checks native retry timing, persistent semaphore ownership and the power manager’s host-service wait. |
| [Messaging task callers](eeprom-frames.md) | [Saved frames](eeprom-frames.ndjson) connect the scheduled task to EEPROM initialization. Service setup is tested separately. |
| [Shared I²C queue](eeprom-queue.md) | [Continuation](eeprom-queue.ndjson.gz) checks RTC and EEPROM reply ownership during 16 more fan retries. |
| [Next acknowledgement](eeprom-cycles.md) | [GPIO backlog and retry](eeprom-cycles.ndjson.gz) follow 39 more fan lookups with synthetic index tags. |
| [Thermal worker delays](worker-delays.md) | [Scheduled continuation](worker-delays.ndjson.gz) covers the short DIMM wait, RTC timeout and 41 fan retries. |
| [DHCPv6 client](dhcp6-client.md) | [Local send trace](dhcp6-client.ndjson.gz) distinguishes a callback from a pending send. |
| [Client timers](client-timers.md) | [Scheduled continuation](client-timers.ndjson.gz) follows three callbacks, the RTC handoff and the next 56 fan retries. |
| [Final EEPROM request](ers-wait.md) | [ERS and RTC dispatches](ers-wait.ndjson.gz) cover 24 further fan retries through count one. |
| [Scheduled poll return](eeprom-return.md) | [The final reply and delay](eeprom-return.ndjson.gz) lead to the original caller after another 24 fan retries. |
| [Service registration and host lookup](ilo-client.md) | [Sync child](eeprom-sync.ndjson.gz), [service call](ilo-call.ndjson.gz), [directory publication](ilo-endpoint.ndjson.gz) and [the resulting client reference](ilo-client.ndjson.gz) are separate checkpoints. |
| [Host exchange and registration](host-service.md) | [Transfers and publication](host-service.ndjson.gz) cover the request, reply, child activation and directory entry. |
| [Host monitors](host-monitors.md) | [Scheduled turns](host-monitors.ndjson.gz) cover receive rotation, monitor creation and host suspension. The [region catalog](region-catalog.md) compares static and runtime ranges. |
| [Host device wait and PERSTAT](perstat.md) | Compare [zero](perstat.ndjson.gz) and [all ones](perstat-high.ndjson.gz) at the same register read through timer 325. |
| [Scheduled embedded-media startup](media-boot.md) | Compare [clear](media-boot-clear.ndjson.gz) and [set](media-boot-set.ndjson.gz) after zero PERSTAT. |
| [Second log publication](second-log.md) | Match the [six shared pages](second-log.ndjson.gz) to their previous publishers and readers. |
| [Configuration round trip](provider-config.md) | Check the [partition 26 exchange](provider-config.ndjson.gz), file submission and three returned buffers. |
| [Board waits](board-wait.md) | Follow [three children and autodet](board-wait.ndjson.gz) through the next idle delivery. |
| [IP-to-ROM return](ip-return.md) | Match the [network and GPIO transfers](ip-return.ndjson.gz) before the configuration request. |
| [Power manager host call](power-host.md) | Check the [OEM transfer](oem-handoff.ndjson.gz), [file and host requests](power-host.ndjson.gz) and [replies](host-replies.ndjson.gz). |
| [Power manager GPIO call](power-gpio.md) | Check the [two replies](power-gpio.ndjson.gz) and intervening modeled USB input. |
| [USB power task](uhci-power.md) | Check [activation, the volatile copy and second GPIO reply](uhci-power.ndjson.gz). |
| [Power manager sleep](power-delay.md) | Compare the [list walker and power task waits](power-delay.ndjson.gz) with the pending fan deadline. |
| [USB listener](usb-listener.md) | Follow [reporter suspension, USB semaphore waits and two internal replies](usb-listener.ndjson.gz). |
| [USB keyboard queue](usb-keyboard.md) | Match [listener callbacks, pending requests and queue registration](usb-keyboard.ndjson.gz) across switches. |
| [Fan timer rearm](fan-rearm.md) | Follow [the next fan retry and DVI queue attachment](fan-rearm.ndjson.gz) across 56 more turns. |
| [DVI services](dvi-services.md) | Match [directory transfers and client waits](dvi-services.ndjson.gz) across 119 turns. |
| [Service publication](service-post.md) | Check [directory, transfer and receive ownership](service-post.ndjson.gz) across 70 turns. |
| [Task monitor](task-monitor.md) | Follow [seven calls and three client exchanges](task-monitor.ndjson.gz) across 52 turns. |
| [USB diagnostic and media wakeup](media-resume.md) | Compare [zero](media-resume.ndjson.gz) and [alternate USB inputs](media-resume-alt.ndjson.gz) through timer 57 and the pending media byte read. |
| [Media poll](media-poll.md) | Compare the [clear](media-poll-clear.ndjson.gz) and [waiting](media-poll-wait.ndjson.gz) responses after a discarded store. |
| [Discovery](discovery.md) | Follow [OEM copies, queue setup and local registration](discovery.ndjson.gz). |
| [ERS storage](ers-storage.md) | Match [service exchanges and PJFS transfers](ers-storage.ndjson.gz) through the next pending command. |
| [ERS readback](ers-readback.md) | Check the [scheduled result and both reads](ers-readback.ndjson.gz) up to handle 50. |
| [ERS services](ers-services.md) | Follow [local IPC, clocks and OEM requests](ers-services.ndjson.gz) to the console byte. |
| [Console startup](console-start.md) | Check [console workers and queue references](console-start.ndjson.gz) through the pending shared-window read. |
| [Console workers](console-workers.md) | Check [shared views, queue stores, exchanges and clock deliveries](console-workers.ndjson.gz). |
| [Listener schedules](listener-clock.md) | Compare [frozen](listener-frozen.ndjson.gz), [larger budget](listener-budget.ndjson.gz) and [clock delivery](listener-clock.ndjson.gz) runs. |
| [Listener worker waits](listener-workers.md) | Check [four activations and the pending asynchronous request](listener-workers.ndjson.gz). |
| [Listener peer](listener-peer.md) | Verify [three NetworkService exchanges](listener-peer.ndjson.gz) after the listener blocks. |
| [Runnable worker clock](busy-worker.md) | Compare [frozen time](busy-frozen.ndjson.gz), [one tick](busy-tick.ndjson.gz) and the [grid through the fan retry](busy-grid.ndjson.gz). |
| [USB resampling](usb-repoll.md) | Check the [scheduled filesystem exchanges, register reads and engine lookup](usb-repoll.ndjson.gz). |
| [Engine exchanges](engine-service.md) | Check [service copies, filesystem calls and task continuity](../../offline/check_engine_service.py) with `python3 -B offline/check_engine_service.py`. |
| [Engine clock schedules](engine-clock.md) | Check [restarts, semaphore ownership and timed exchanges](../../offline/check_engine_clock.py) with `python3 -B offline/check_engine_clock.py`. |
| [Engine buffer handoff](dvc-buffer.md) | Verify [fills, transfers and timer ownership](../../offline/check_dvc_buffer.py) with `python3 -B offline/check_dvc_buffer.py`. |
| [ERS wake and beacon startup](beacon-start.md) | Verify [ERS reads, peer calls and notifier selection](../../offline/check_beacon_start.py) with `python3 -B offline/check_beacon_start.py`. |
| [Beacon workers and fan retry](beacon-retry.md) | Verify [transfers and timer rearming](../../offline/check_beacon_retry.py) with `python3 -B offline/check_beacon_retry.py`. |
| [Partition 44 network client](network-client.md) | Check [lookup growth, split replies and timer progress](../../offline/check_network_client.py) with `python3 -B offline/check_network_client.py`. |
| [SNMP log worker](snmp-log.md) | Check [service transfers and endpoint ownership](../../offline/check_snmp_log.py) with `python3 -B offline/check_snmp_log.py`. |
| [Power manager wake](power-wake.md) | Compare both [synthetic GPIO cases](../../offline/check_power_wake.py) with `python3 -B offline/check_power_wake.py`. |
| [Power-state monitor](power-monitor.md) | Verify the device wait and both service workers with `python3 -B offline/check_monitor_trace.py`. |
| [Fan power and sleep trials](fan-power-trial.md) | Check both selector cases with `python3 -B offline/check_fan_power_trial.py` and six activations with `python3 -B offline/check_fan_sleep_trial.py`. |
| [HEALTH service queues](health-queue-trial.md) | Run `python3 -B offline/check_health_queue_trial.py` for three clears, four endpoints and four activations. |
| [IML delivery and parent suspension](iml-trial.md) | Run `python3 -B offline/check_iml_trial.py` to verify both GPIO cases and the timer deadline. |
| [Engine resume during the fan wait](engine-resume-trial.md) | Run `python3 -B offline/check_engine_trial.py` to check the buffer, platform samples and timer through turn 607. |
| [Fan output count](iml-trial.md#what-another-fan-pass-could-establish) | Use the [isolated ARM instructions](iml-trial.md#reproduce) to compare channel stores across two modes and three counts. |
| [Cold fan index construction](fan-volume.md) | Run `python3 -B offline/check_fan_volume.py` to verify the two builds, three locks and event 127 wait. |
| [Populated reload through lock release](volume-events.md) | Run `python3 -B offline/check_volume_events.py` to check five timer wakes, the third build, two transfers and the queued event. |
| [Populated table after event 128](volume-wake.md) | Run `python3 -B offline/check_volume_wake.py` for receipt, 30 record transfers and three network waits. |
| [Populated startup through wait 23](volume-retries.md) | Run `python3 -B offline/check_volume_retries.py` to follow 20 more waits, service queue creation, EEPROM and STACKVAS. |
| [Populated network parent wake](volume-stack.md) | Run `python3 -B offline/check_volume_stack.py` to check 47 retries, seven queues, the ROM reply and timer 45. |
| [Populated NetworkService exchange](volume-naming.md) | Run `python3 -B offline/check_volume_naming.py` for the wait-72 control and HEALTH’s reply under isolated naming. |
| [Populated SNTP startup](volume-sntp.md) | Run `python3 -B offline/check_volume_sntp.py` to follow the queued network call, both HEALTH replies and the table at the SMIF lookup. |
| [Populated SMIF retries](volume-smif.md) | Run `python3 -B offline/check_volume_smif.py` to check the three HEALTH wakeups and both CHIF paths before the pending store. |
| [Populated SMIF handoff](volume-chif.md) | Run `python3 -B offline/check_volume_chif.py` for registration, both layout cases and the suspended HEALTH child. |
| [Populated interface startup](volume-interface.md) | Run `python3 -B offline/check_volume_interface.py` to follow child dispatch, media replies, the GPIO queue and the sampled table. |
| [Populated GPIO and PECI](volume-peci.md) | Run `python3 -B offline/check_volume_peci.py` to check the GPIO wake, modeled comparisons, child entries and pending device wait. |
| [Populated device timeout](volume-timeout.md) | Run `python3 -B offline/check_volume_timeout.py` to check notification ownership, callback delivery, queue cleanup and the retained table. |
| [Populated fan startup](volume-fan.md) | Run `python3 -B offline/check_volume_fan.py` for the second timeout, child registrations, 14 record stores and ownership at timer 407. |
| [Populated fan rearm](volume-retry.md) | Run `python3 -B offline/check_volume_retry.py` to match the fan wake to its timer, lock and the pending I²C clients. |
| [Populated EEPROM reply](volume-i2c.md) | Run `python3 -B offline/check_volume_i2c.py` for both power-service callers and the queued clock request. |
| [Service discovery with populated records](volume-discovery.md) | Run `python3 -B offline/check_service_chain.py` and `python3 -B offline/check_volume_discovery.py` for the reference service chain, shared I²C queue and two GPIO schedules. |
| [Populated EEPROM poll return](volume-return.md) | Run `python3 -B offline/check_volume_return.py` for the last five attempts, caller stack and four discovery clients. |
| [Indexed iLOService startup](volume-service.md) | Run `python3 -B offline/check_volume_service.py` for child creation, publication, client replies and receive reuse. |
| [Native fan index construction](fan-index.md) | Run [the isolated index test](fan-index.md#reproduce) for stock record reads, publication, lookup and channel output. |
| [Cold registration](power-registration.md) | Check the queue and linked service with `python3 -B offline/check_power_registration.py`. |
| [Power API launch](power-api-trial.md) | Check the cold task launch and directory snapshots with `python3 -B offline/check_power_api_trial.py`. |
| [Reusable worker trials](worker-trials.md) | Check [process isolation](../../offline/test_worker_trials.py) with `"$REPLAY_PYTHON" -B offline/test_worker_trials.py`. |

## Check the saved runs

Run from the repository root with Python 3. These commands check recorded events without executing ARM instructions.

```sh
python3 -B offline/check_gpio_queue_trace.py
python3 -B offline/check_gpio_index_trace.py
python3 -B offline/check_gpio_reply_trace.py
python3 -B offline/check_gpio_peer_trace.py
python3 -B offline/check_gpio_second_trace.py
python3 -B offline/check_gpio_scan_trace.py
python3 -B offline/check_peci_start_trace.py
python3 -B offline/check_peci_clients_trace.py
python3 -B offline/check_peci_wait_trace.py
python3 -B offline/check_peci_timeout_trace.py
python3 -B offline/check_peci_domains_trace.py
python3 -B offline/check_thermal_workers_trace.py
python3 -B offline/check_fan_startup_trace.py
python3 -B offline/check_fan_retry_trace.py
python3 -B offline/check_eeprom_queue_trace.py
python3 -B offline/check_eeprom_frames.py
python3 -B offline/check_eeprom_cycles.py
python3 -B offline/check_worker_delays_trace.py
python3 -B offline/check_dhcp6_client_trace.py
python3 -B offline/check_client_timers.py
python3 -B offline/check_ers_wait.py
python3 -B offline/check_eeprom_return.py
python3 -B offline/check_eeprom_sync.py
python3 -B offline/check_ilo_call.py
python3 -B offline/check_ilo_endpoint.py
python3 -B offline/check_ilo_client.py
python3 -B offline/check_host_service.py
python3 -B offline/check_host_monitors.py
python3 -B offline/check_perstat.py
python3 -B offline/check_media_boot.py
python3 -B offline/check_second_log.py
python3 -B offline/check_provider_config.py
python3 -B offline/check_board_wait.py
python3 -B offline/check_ip_return.py
python3 -B offline/check_power_host.py
python3 -B offline/check_host_replies.py
python3 -B offline/check_power_gpio.py
python3 -B offline/check_uhci_trace.py
python3 -B offline/check_power_delay.py
python3 -B offline/check_usb_listener.py
python3 -B offline/check_usb_keyboard.py
python3 -B offline/check_fan_rearm.py
python3 -B offline/check_dvi_services.py
python3 -B offline/check_service_post.py
python3 -B offline/check_task_monitor.py
python3 -B offline/check_media_resume.py
python3 -B offline/check_media_poll.py
python3 -B offline/check_discovery.py
python3 -B offline/check_ers_storage.py
python3 -B offline/check_ers_readback.py
python3 -B offline/check_ers_services.py
python3 -B offline/check_console_start.py
python3 -B offline/check_console_workers.py
python3 -B offline/check_listener_clock.py
python3 -B offline/check_listener_workers.py
python3 -B offline/check_listener_peer.py
python3 -B offline/check_busy_worker.py
python3 -B offline/check_usb_repoll.py
python3 -B offline/check_fan_deadline.py
```

To execute the ARM code, follow [offline setup](../../offline/README.md) and run the retry clock script with `--through-gpio-queue`, `--through-gpio-index`, `--through-gpio-reply`, `--through-gpio-peer`, `--through-gpio-second`, `--through-gpio-scan` or one of the PECI checkpoints (`--through-peci-start`, `--through-peci-clients`, `--through-peci-wait`, `--through-peci-timeout`, `--through-peci-domains`), followed by `--through-thermal-workers`, `--through-fan-startup`, `--through-fan-retry`, `--through-eeprom-queue`, `--through-eeprom-cycles`, `--through-worker-delays`, `--through-dhcp6-client`, `--through-client-timers`, `--through-ers-wait` and `--through-eeprom-return` for the later polls. The [service checkpoints](ilo-client.md) continue through `--through-ilo-client` and [host publication](host-service.md) with `--through-host-service`. Use `--through-host-monitors` for the subsequent host suspension. The [PERSTAT commands](perstat.md) follow both register samples. The [media runs](media-boot.md) continue from zero with `--through-media` or `--through-media-set`. The clear path continues with `--through-second-log`, `--through-provider-config`, `--through-board-wait`, `--through-ip-return`, `--through-power-host`, `--through-power-gpio`, `--through-uhci-power`, `--through-power-delay`, `--through-usb-listener`, `--through-usb-keyboard`, `--through-fan-rearm`, `--through-dvi-services`, `--through-service-post`, `--through-task-monitor`, `--through-media-resume`, `--through-media-resume-alt`, `--through-media-poll-clear`, `--through-media-poll-wait`, `--through-discovery` then `--through-ers-storage` followed by `--through-ers-readback`, `--through-ers-services` then `--through-console-start` and `--through-console-workers`. The listener schedule controls and timed continuation are listed in [the runner guide](health-retry-clock.md). A matching trace reproduces behavior with the specified inputs. The synthetic register values remain unverified on physical hardware.
