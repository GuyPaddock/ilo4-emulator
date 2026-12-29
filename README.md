# DL380 Gen9 iLO 4 thermal emulation

This project studies how HPE iLO 4 v2.77 controls the six fans in a ProLiant DL380 Gen9. It combines measurements from the server with offline execution of stock ARM code. The practical question is whether a brief downward hold can reduce audible fan hunting while iLO retains immediate authority to increase cooling.

## Try the replay without firmware

From the repository root, run these checks with Python 3. They use the standard library and tracked evidence only.

```sh
python3 -B offline/check_gpio_index_trace.py
python3 -B offline/check_gpio_reply_trace.py
python3 -B -m unittest discover -s offline -p 'test_fan_hold.py'
```

The first two commands check recorded event sequences and deliberately altered copies. The third exercises the fan policy against synthetic cases and captured data. To execute ARM code, see [offline setup and commands](offline/README.md).

## What works today

| Question | Evidence and limits |
| --- | --- |
| How far does startup run? | The exploratory [cold replay](evidence/lifecycle/fan-startup.md) follows HEALTH through native fan creation, scheduler dispatch and acquisition of semaphore 87. The first pass sees empty platform ranges. The [first retry](evidence/lifecycle/fan-retry.md) finds the power manager still waiting on the host service. In the [next 16 retries](evidence/lifecycle/eeprom-queue.md), the shared I²C worker handles clock and EEPROM requests while service discovery remains blocked. The [messaging stack](evidence/lifecycle/eeprom-frames.md) identifies the initializer that precedes the service call. The [next poll](evidence/lifecycle/eeprom-cycles.md) spans 39 more retries. The [thermal workers](evidence/lifecycle/worker-delays.md) resume during 41 further fan retries. The [DHCPv6 client](evidence/lifecycle/dhcp6-client.md) then returns from a local send with its request still pending. The [timer continuation](evidence/lifecycle/client-timers.md) follows three callbacks and 56 further fan retries through EEPROM attempt two. The [final request](evidence/lifecycle/ers-wait.md) queues after 24 more retries. The [poll returns one](evidence/lifecycle/eeprom-return.md) after another 24. The [host task now resolves iLOService](evidence/lifecycle/ilo-client.md). The [first host exchange](evidence/lifecycle/host-service.md) leads to `hostService` registration. After [monitor startup](evidence/lifecycle/host-monitors.md) the host parent suspends itself. The [PERSTAT comparison](evidence/lifecycle/perstat.md) reaches timer 325 with two different register samples. The [scheduled media comparison](evidence/lifecycle/media-boot.md) reaches a 100 ms wait or a pending device read. The clear branch continues through [log publication](evidence/lifecycle/second-log.md), [configuration readback](evidence/lifecycle/provider-config.md), [device waits](evidence/lifecycle/board-wait.md) the [IP-to-ROM file request](evidence/lifecycle/ip-return.md) and the power manager’s [host](evidence/lifecycle/power-host.md) and [GPIO](evidence/lifecycle/power-gpio.md) replies. The [power task sleeps after three GPIO calls](evidence/lifecycle/power-delay.md). The [USB listener](evidence/lifecycle/usb-listener.md) completes two internal requests before [keyboard queue registration](evidence/lifecycle/usb-keyboard.md). The [fan wakes and rearms its timer](evidence/lifecycle/fan-rearm.md). [DVI publishes two endpoints](evidence/lifecycle/dvi-services.md) while the timer runs. [Service registration](evidence/lifecycle/service-post.md) leads to [seven monitor calls and three round trips](evidence/lifecycle/task-monitor.md). The [USB diagnostic returns and embedded media resumes](evidence/lifecycle/media-resume.md). The [media poll](evidence/lifecycle/media-poll.md) can lead to [discovery registration](evidence/lifecycle/discovery.md), [ERS storage calls](evidence/lifecycle/ers-storage.md) and [two verified readbacks](evidence/lifecycle/ers-readback.md). After [nine more clock deliveries](evidence/lifecycle/ers-services.md), the [text console](evidence/lifecycle/console-start.md) requests shared memory. The [console workers](evidence/lifecycle/console-workers.md) run through eleven more clock deliveries, leaving 25.983 simulated ms on the fan retry timer. The [listener comparison](evidence/lifecycle/listener-clock.md) separates a service budget limit from clock delivery. [Four workers block on one semaphore](evidence/lifecycle/listener-workers.md). The [selected peer](evidence/lifecycle/listener-peer.md) completes three local exchanges. The [runnable clock comparison](evidence/lifecycle/busy-worker.md) reaches another failed lookup and a 125 ms fan wait on the modeled grid. The [USB continuation](evidence/lifecycle/usb-repoll.md) reaches the engine’s successful local lookup. The [engine](evidence/lifecycle/engine-service.md) completes two local exchanges. After [beacon worker startup](evidence/lifecycle/beacon-retry.md) the HEALTH parent and fan worker retry and each arm another 125 ms wait. After [two local network exchanges](evidence/lifecycle/network-client.md) the fan timer has 52 simulated ms left. HEALTH still awaits `pwrmgr_api` and the first PWM dispatch. |
| How can I retry one worker quickly? | [Worker trials](evidence/lifecycle/worker-trials.md) reuse an in-memory checkpoint for exploratory runs. Use a fresh cold replay for verification. |
| Can the fan worker produce PWM? | [Staged worker tests](health-lifecycle.md) run repeated stock thermal passes and fault scenarios with prepared state. The cold replay has yet to issue its first PWM command. |
| What does the hold change? | The [offline candidate](PROGRESS.md) delays small decreases on fans 4–6 for up to five seconds. [Qualification](hold-qualification.md) and [integration limits](firmware-integration.md) explain what remains unproven. |

A replay match establishes behavior under the documented inputs. It cannot establish physical cooling, acoustic benefit, safe installation or recovery. This repository provides no live fan controller.

## Find your way around

- [Project mission](emulation-mission.md) and [HEALTH lifecycle](health-lifecycle.md) cover the engineering goals and execution boundaries.
- [Evidence guide](evidence/README.md) separates measurements from emulator output. [The lifecycle guide](evidence/lifecycle/README.md) explains why the replay needs the ordered Python diffs.
- [Fan investigation](ilo4-fan-report.md) and [M40 workload measurements](m40-stock-cuda-report.md) give the hardware context.
- [Stock reference checks](offline/recovery/README.md) and the [recovery decision tree](recovery-decision-tree.md) cover separate integrity and service questions.
- [AGENTS.md](AGENTS.md) indexes contributor guidance by directory.
