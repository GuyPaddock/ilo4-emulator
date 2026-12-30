# Running the offline experiments

Run commands from the repository root on Linux. The short checks in the [project README](../README.md) work without the ARM emulator. None of these commands requires a connection to the server.

## Choose the correct input

| File | Use |
| --- | --- |
| `app.elf` | Stock application code for [qualification](qualification/README.md) and staged worker execution |
| `ilo4_277.bin` | Stock update image for kernel and application startup. Some guides call this `firmware.bin`. |
| `CP046020.scexe` | Original package for [checking the reference files together](recovery/README.md) |

Supply the reference files separately. The commands below assume the local filenames under `.replay-cache/`. A known working environment uses Python 3.13 with Unicorn 2.1.4. Set `REPLAY_PYTHON` to the absolute path of an interpreter with that dependency. Leave Python assertions enabled.

```sh
export REPLAY_PYTHON="$PWD/.replay-cache/venv/bin/python"
"$REPLAY_PYTHON" -c 'import unicorn; print(unicorn.__version__)'
```

The shell runners use Bash, GNU coreutils, tar, gzip, patch and diff. The compiled policy suite also uses unzip, a C11 compiler, Clang with its ARM target, llvm-nm, llvm-readelf and llvm-objcopy.

## Pick one run

| Goal | Command from the project root |
| --- | --- |
| Analyze recorded fan transitions and timing assumptions | `python3 -B offline/replay.py` |
| Compare the working hold implementation with the archived expectations | `bash offline/verify-replay.sh --worktree .replay-cache/app.elf` |
| Run application lifecycle regressions | `bash offline/verify-lifecycle.sh .replay-cache/app.elf` |
| Include kernel and early network checks | `bash offline/verify-lifecycle.sh .replay-cache/app.elf .replay-cache/ilo4_277.bin` |
| Follow exploratory startup through PECI monitor activation | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-gpio-scan` |
| Follow exploratory startup through PECI feeder activation | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-peci-start` |
| Follow exploratory startup through the first feeder dispatch and platform request | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-peci-clients` |
| Follow exploratory startup through the first IODPECI wait | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-peci-wait` |
| Follow exploratory startup through the first IODPECI timeout and cleanup | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-peci-timeout` |
| Follow exploratory startup through the second domain timeout and CPU activation | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-peci-domains` |
| Follow exploratory startup through CPU dispatch and drive-temperature activation | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-thermal-workers` |
| Follow exploratory startup through native fan creation, dispatch and its first lookup wait | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-fan-startup` |
| Follow the original fan through timer expiry and a second power-manager lookup | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-fan-retry` |
| Follow both I²C replies, check the [messaging stack](../evidence/lifecycle/eeprom-frames.md) and test isolated service setup | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-eeprom-queue` |
| Follow the [GPIO backlog and next EEPROM attempt](../evidence/lifecycle/eeprom-cycles.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-eeprom-cycles` |
| Compare [scheduled CPU and DIMM waits](../evidence/lifecycle/worker-delays.md) with four isolated sleep sites | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-worker-delays` |
| Trace [two local DHCPv6 sends](../evidence/lifecycle/dhcp6-client.md) through callback and direct return | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-dhcp6-client` |
| Follow [three client timers and RTC handoff](../evidence/lifecycle/client-timers.md) through EEPROM attempt two | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-client-timers` |
| Trace [partition 35 and the last EEPROM request](../evidence/lifecycle/ers-wait.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-ers-wait` |
| Trace [the scheduled EEPROM return](../evidence/lifecycle/eeprom-return.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-eeprom-return` |
| Trace [sync activation, service creation, publication and the host lookup](../evidence/lifecycle/ilo-client.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-ilo-client` |
| Follow the [host exchange through hostService publication](../evidence/lifecycle/host-service.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-host-service` |
| Check [host monitor startup](../evidence/lifecycle/host-monitors.md) and the [kernel catalog](../evidence/lifecycle/region-catalog.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-host-monitors` |
| Compare [PERSTAT register samples](../evidence/lifecycle/perstat.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-perstat` and repeat with `--through-perstat-high` |
| Compare [scheduled media status samples](../evidence/lifecycle/media-boot.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-media` and repeat with `--through-media-set` |
| Follow the [second log publication](../evidence/lifecycle/second-log.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-second-log` |
| Verify [configuration readback and partition 26](../evidence/lifecycle/provider-config.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-provider-config` |
| Check [the child waits and autodet](../evidence/lifecycle/board-wait.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-board-wait` |
| Follow [the returning IP-to-ROM task](../evidence/lifecycle/ip-return.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-ip-return` |
| Follow [power manager host messages](../evidence/lifecycle/power-host.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-power-host` |
| Check [power manager GPIO delivery](../evidence/lifecycle/power-gpio.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-power-gpio` |
| Follow [USB power startup and the second GPIO reply](../evidence/lifecycle/uhci-power.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-uhci-power` |
| Compare [power and fan timer deadlines](../evidence/lifecycle/power-delay.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-power-delay` |
| Follow the [USB listener](../evidence/lifecycle/usb-listener.md) through two internal NetworkService replies | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-usb-listener` |
| Check [asynchronous returns and USB keyboard queue registration](../evidence/lifecycle/usb-keyboard.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-usb-keyboard` |
| Follow [fan timer expiry, service retry and DVI startup](../evidence/lifecycle/fan-rearm.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-fan-rearm` |
| Check [DVI registration and InetServer waits](../evidence/lifecycle/dvi-services.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-dvi-services` |
| Check [DVI transfers and service registration](../evidence/lifecycle/service-post.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-service-post` |
| Check [monitor calls and service replies](../evidence/lifecycle/task-monitor.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-task-monitor` |
| Compare [scheduled USB samples and media wakeup](../evidence/lifecycle/media-resume.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-media-resume` or `--through-media-resume-alt` |
| Check the [isolated media byte update](../evidence/lifecycle/media-resume.md#isolated-next-step) | `PYTHONPATH=offline/qualification:offline/recovery .replay-cache/venv/bin/python -B offline/check_media_byte.py .replay-cache/ilo4_277.bin` |
| Compare [media poll outcomes](../evidence/lifecycle/media-poll.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-media-poll-clear` or `--through-media-poll-wait` |
| Check [discovery registration and queue sizing](../evidence/lifecycle/discovery.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-discovery` |
| Follow [ERS service and storage calls](../evidence/lifecycle/ers-storage.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-ers-storage` |
| Follow [scheduled PJFS readback](../evidence/lifecycle/ers-readback.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-ers-readback` |
| Follow [ERS IPC and nine clock deliveries](../evidence/lifecycle/ers-services.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-ers-services` |
| Follow [console startup with a modeled zero byte](../evidence/lifecycle/console-start.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-console-start` |
| Follow [console workers and eleven idle deliveries](../evidence/lifecycle/console-workers.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-console-workers` |
| Compare [frozen time and runnable clock delivery](../evidence/lifecycle/listener-clock.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-listener-clock` or use `--through-listener-frozen` and `--through-listener-budget` |
| Follow [four workers and the parent wait](../evidence/lifecycle/listener-workers.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-listener-workers` |
| Trace the [selected listener peer](../evidence/lifecycle/listener-peer.md) through three local replies | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-listener-peer` |
| Compare [clock delivery during runnable work](../evidence/lifecycle/busy-worker.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-busy-grid` or use `--through-busy-frozen` and `--through-busy-tick` |
| Follow [USB resampling and the engine lookup](../evidence/lifecycle/usb-repoll.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-usb-repoll` |
| Follow [engine exchanges](../evidence/lifecycle/engine-service.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-engine-service` |
| Compare [engine clock schedules](../evidence/lifecycle/engine-clock.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-engine-grid` or use `--through-engine-frozen` and `--through-engine-half` |
| Follow the [engine buffer handoff](../evidence/lifecycle/dvc-buffer.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-dvc-buffer` |
| Follow [ERS and beacon startup](../evidence/lifecycle/beacon-start.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-beacon-start` |
| Follow [beacon workers through the next fan retry](../evidence/lifecycle/beacon-retry.md) | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-beacon-retry` |
| Follow the [partition 44 client](../evidence/lifecycle/network-client.md) through two local exchanges | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-network-client` |
| Follow the [SNMP log worker](../evidence/lifecycle/snmp-log.md) through 20 further samples | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-snmp-log` |
| Compare the [power wake](../evidence/lifecycle/power-wake.md) with three simulated bytes set to zero or 255 | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-power-wake` or repeat with `--through-power-wake-high` |
| Follow the [power-state monitor](../evidence/lifecycle/power-monitor.md) through the second filesystem handoff | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-power-monitor` |
| Repeat [exploratory worker trials](../evidence/lifecycle/worker-trials.md) from one cold startup | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --trial-network-client` |
| Branch after the SNMP log worker with both recordings checked | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --trial-snmp-log` |
| Branch at power child selection after checking all three recordings | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --trial-power-wake` |
| Branch at the second power service worker after checking four recordings | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --trial-power-monitor` |
| Follow API launch from cold startup | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-power-api` |
| Continue through service publication | `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --through-power-registration` |
| Check [HEALTH power and sleep trials](../evidence/lifecycle/fan-power-trial.md) | `python3 -B offline/check_fan_power_trial.py` and `python3 -B offline/check_fan_sleep_trial.py` |
| Branch after the fan arms its two-second wait | [Service publications](../evidence/lifecycle/health-queue-trial.md) with `bash offline/verify-health-retry-clock.sh .replay-cache/ilo4_277.bin --trial-fan-sleep` |
| Compare IML delivery and fan deadlines | Run `python3 -B offline/check_iml_trial.py` or follow the [fresh trial instructions](../evidence/lifecycle/iml-trial.md). |
| Check engine resume and the shared fan page | Run `python3 -B offline/check_engine_trial.py` or follow the [scheduled and isolated checks](../evidence/lifecycle/engine-resume-trial.md#reproduce). |
| Separate fan routine entry from PWM stores | Run [six isolated mode and count controls](../evidence/lifecycle/iml-trial.md#reproduce) with Unicorn and the pinned stock reference. |
| Follow the scheduled UEFI lookup and both index builds | Use [the populated cold branch](../evidence/lifecycle/fan-volume.md#reproduce) or run `python3 -B offline/check_fan_volume.py` on its recording. |
| Verify the third build and lock release | Run `python3 -B offline/check_volume_events.py` or [replay the populated event sequence](../evidence/lifecycle/volume-events.md#reproduce). |
| Check event 128 receipt and all 30 platform logs | Run `python3 -B offline/check_volume_wake.py` or [repeat the cold run through three network waits](../evidence/lifecycle/volume-wake.md#reproduce). |
| Follow network retries with the released table | Run `python3 -B offline/check_volume_retries.py` or [repeat the populated startup through wait 23](../evidence/lifecycle/volume-retries.md#reproduce). |
| Check the populated path up to STACKVAS selection | Run `python3 -B offline/check_volume_stack.py` or [repeat the cold startup through the wake](../evidence/lifecycle/volume-stack.md#reproduce). |
| Compare the populated naming branches | Run `python3 -B offline/check_volume_naming.py` or [repeat from startup with modeled naming](../evidence/lifecycle/volume-naming.md#reproduce). |
| Follow the populated SNTP client | Run `python3 -B offline/check_volume_sntp.py` or [repeat from startup to SMIF](../evidence/lifecycle/volume-sntp.md#reproduce). |
| Follow populated SMIF retries and CHIF startup | Run `python3 -B offline/check_volume_smif.py` or [replay both inputs from startup](../evidence/lifecycle/volume-smif.md#model-and-reproduction). |
| Check SMIF binding and channel 16 with populated records | Run `python3 -B offline/check_volume_chif.py` or [replay both record layouts](../evidence/lifecycle/volume-chif.md#reproduction). |
| Follow the populated HEALTH parent to the GPIO queue | Run `python3 -B offline/check_volume_interface.py` or [replay the interface tasks](../evidence/lifecycle/volume-interface.md#reproduction). |
| Follow the populated GPIO reads to IODPECI | Run `python3 -B offline/check_volume_peci.py` or [replay the comparisons from startup](../evidence/lifecycle/volume-peci.md#reproduction). |
| Follow the first populated PECI timeout | Run `python3 -B offline/check_volume_timeout.py` or [replay through kernel cleanup](../evidence/lifecycle/volume-timeout.md#reproduction). |
| Follow the populated cold boot to the first fan wait | Run `python3 -B offline/check_volume_fan.py` or [run the native startup and task registration](../evidence/lifecycle/volume-fan.md#reproduction). |
| Follow fan retries and the pending I²C pair | Run `python3 -B offline/check_volume_retry.py` and `python3 -B offline/check_volume_i2c.py` or [replay the cold schedule](../evidence/lifecycle/volume-i2c.md#reproduction). |
| Trace service publication dependencies and compare two GPIO inputs | Run `python3 -B offline/check_service_chain.py` and `python3 -B offline/check_volume_discovery.py` or [execute both cold schedules](../evidence/lifecycle/volume-discovery.md#reproduction). |
| Follow the indexed messaging task through its last five EEPROM attempts | Run `python3 -B offline/check_volume_return.py` or [replay the populated continuation](../evidence/lifecycle/volume-return.md#reproduction). |
| Check iLOService publication and both receive records on the indexed schedule | Run `python3 -B offline/check_volume_service.py` or [reproduce startup](../evidence/lifecycle/volume-service.md) with `--through-volume-service`. |
| Build the channel index from platform records | Run [the isolated loader and index tests](../evidence/lifecycle/fan-index.md#reproduce) against captured register descriptors and synthetic records. |
| Check the [registration result](../evidence/lifecycle/power-registration.md) | `python3 -B offline/check_power_registration.py` |
| Check the [API launch](../evidence/lifecycle/power-api-trial.md) | `python3 -B offline/check_power_api_trial.py` |
| Check [isolated PJFS command 10 dispatch](../evidence/lifecycle/ers-storage.md#isolated-command-10-dispatch) | `PYTHONPATH=offline/qualification:offline/recovery .replay-cache/venv/bin/python -B offline/check_pjfs_command10.py .replay-cache/ilo4_277.bin` |
| Isolate [USB diagnostic branches](../evidence/lifecycle/task-monitor.md#isolated-usb-diagnostic) | `PYTHONPATH=offline/qualification:offline/recovery .replay-cache/venv/bin/python -B offline/check_usb_diagnostic.py .replay-cache/ilo4_277.bin` |

The last run takes several minutes. Use the [checkpoint list](../evidence/lifecycle/health-retry-clock.md) to stop earlier. A failed assertion or mismatched trace identifies a divergence to investigate.

## Which sources run?

- `verify-replay.sh --worktree` runs the checkout against the expectations in `*-replay-complete.zip`. Inside the extracted replay bundle, omit `--worktree`.
- `verify-lifecycle.sh` runs the [qualification sources](qualification/) directly.
- `verify-health-retry-clock.sh` assembles a temporary Python tree from the baseline inside `*-post-publication-replay.tar.gz`, selected helper modules and [ordered diffs](../evidence/lifecycle/README.md). The extracted bundle supplies `reference-source.tar.gz` directly. Editing the checkout's baseline alone will not change that run.

## Find a reproduction archive

Use the filename patterns below from the repository root. Each matches one archive. Extract the selected file into an empty directory.

### Policy replay

`*-replay-complete.zip` contains the policy tests and expected results. Run the verification script from the extracted project directory.

### Cold-start replay

`*-post-publication-replay.tar.gz` supplies the baseline source archive and checkpoint runner for [HEALTH startup](../evidence/lifecycle/health-retry-clock.md).

### Exploratory replay

`*-blackbox-exploratory.tar.gz` contains the earlier BLACKBOX experiment described in the [lifecycle report](../health-lifecycle.md).
