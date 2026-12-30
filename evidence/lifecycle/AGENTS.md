# Lifecycle replay instructions

## Purpose

Make each startup checkpoint reproducible and state where native execution stops.

## Ownership

This directory owns [checkpoint reports, traces and ordered Python diffs](README.md). [Offline tools](../../offline/AGENTS.md) own the runners and checkers. [Qualification](../../offline/qualification/AGENTS.md) owns the baseline emulator code.

## Local Contracts

- Match each diff to the exact source state assembled by its runner. Preserve earlier checkpoints and the runner's prerequisite order.
- Separate observations from synthetic inputs. Identify the task, event and pending work at the stopping point. Distinguish delivery of a request from execution of its handler.
- Pair the [fan publication log](fan-publication.log) with [fan startup](fan-startup.md). It records one observation per reload branch. Only the empty branch reaches this fan checkpoint.
- Keep the [first retry](fan-retry.md) tied to the fan, timer and semaphore in the preceding startup trace. Isolated constructor arguments cannot establish cold service registration.
- For [shared I²C transactions](eeprom-queue.md), match both linked records and the server queue to the previous checkpoint. A worker timer alone cannot identify the client.
- Keep [EEPROM caller frames](eeprom-frames.md) separate from the queue stream. Check scheduled and isolated stack layouts against the same call sites and keep their service outcomes separate.
- For the [continued poll](eeprom-cycles.md), verify the paired GPIO sender separately from queued clients. Keep the synthetic index transition explicit and compare both new frames with the scheduled messaging task.
- Match [later worker sleeps](worker-delays.md) to the registered child, call site, converted argument and native timer. A delay reached in isolation is insufficient evidence of a scheduled wait.
- Keep the [DHCPv6 callback](dhcp6-client.md), pending send and timer distinct. Verify reciprocal record links and the selected native return address before interpreting a send result.
- For [client timer replays](client-timers.md), join the previous partial poll to the new events before counting a full EEPROM cycle. Check RTC semaphore ownership at each wait and release. Either worker can block.
- Link [partition 35](ers-wait.md) to its posted timer and endpoint in the USB trace. Compare the frame base with aligned SP and check the RTC waiter before accepting a switch into kernel idle.
- For the [scheduled poll return](eeprom-return.md), match the caller PC and SP to the live stack. Separate transport status, reply status and the caller result. Count fan lookups by task.
- For [service publication](ilo-client.md), distinguish the client semaphore, queue and endpoint. Track object types across handle reuse and both waiters on the worker semaphore. Compare the host lookup with the first retry stack and the published object before tracing delivery.
- For the [host exchange](host-service.md), verify paired and queued receives separately, both destination pages and the changed waiter order. Keep modeled register values distinct from physical observations.
- For [monitor startup](host-monitors.md), distinguish the selected task from the service client. Tie semaphore lookups to their broker records. Compare [kernel regions](region-catalog.md) by name and preserve distinct static and runtime bounds.
- Compare the [PERSTAT runs](perstat.md) up to the sampled read and at the shared timer deadline. Keep the logger exchange counts separate. Preserve the difference between a recorded guest store and a hardware effect.
- Keep [scheduled media branches](media-boot.md) on the zero PERSTAT path. Distinguish the clear branch’s modeled board byte and outstanding timer from the set branch’s pending device read.
- For the [second log publication](second-log.md), compare each page with its most recent producer or consumer. Check the prepared and published page separately. Preserve same-partition descriptor checks.
- Tie [configuration readback](provider-config.md) to the submitted bytes, each caller’s destination and the registered service objects. A simulated file cannot establish the physical configuration.
- Keep shared fixture hashes separate from the manifest of original captures.
- For [board waits](board-wait.md), separate retained register changes from discarded stores. Match scheduled device references to their driver and blocked task. An isolated argument check cannot establish a device completion.
- For [IP-to-ROM](ip-return.md), verify the earlier network endpoint, both transfer records and retained GPIO byte. A local service response cannot establish an external connection.
- For [power manager messages](power-host.md), keep the supplemental OEM event separate from the older trace. Match replies to both request records. Distinguish [GPIO delivery](power-gpio.md) from client interpretation and hardware effects.
- At [USB power startup](uhci-power.md), check both device identities and the bounded volatile copy. Keep [timer arguments](power-delay.md), actual kernel deadlines and scheduled resumptions distinct. Match handles within their owning namespace.
- At the [USB listener](usb-listener.md), distinguish synthetic halfwords, scheduled IPC and elapsed simulated time. Internal NetworkService traffic cannot establish external connectivity.
- For [keyboard queue registration](usb-keyboard.md), link the callback return to its saved PC and SP. Track the pending request separately and distinguish instruction budgets from simulated elapsed time.
- For [fan rearm](fan-rearm.md), compare the last prior clock delivery and first crossing against the original deadline. Keep the fan lookup distinct from other HEALTH clients and isolate constructor sizing from service publication.
- At [DVI publication](dvi-services.md), distinguish queue and service endpoints. Link partition 26 to the published object before claiming delivery. Preserve request ownership across the blocked InetServer send.
- Link [service registration](service-post.md) to the posted receive and its subsequent [monitor and client calls](task-monitor.md). Match handles within their owning partitions. Keep the monitor sleep separate from the HEALTH deadline and retain only transfer metadata.
- Compare [media wakeup](media-resume.md) with the timer armed on the clear branch and the pending read on the set branch. Normalize only the two USB samples. Do not infer self-test success from the logging call.
- Compare the [two poll outcomes](media-poll.md) from the same pending read. The fan deadline follows the waiting branch through [discovery](discovery.md) and [ERS storage](ers-storage.md) through [readback](ers-readback.md). Preserve the split at the pending command within the same scheduled turn. Exclude paths and hashes from these service traces and distinguish successful IPC from file-operation results.
- Link [ERS service calls](ers-services.md) to the pending handle 50 submission. Retain clock deliveries separately from instruction slices. Keep the [console byte](console-start.md) pending in the predecessor and distinguish the modeled value from the observed store.
- Preserve the [console workers](console-workers.md) boundary at partition 6 timer 55. Record queue and BLACKBOX metadata only. Keep the retry deadline separate from first PWM dispatch.
- The [listener schedules](listener-clock.md) share a prefix. Only the timed branch continues to [worker activation](listener-workers.md). Exclude paths, raw buffers and payload hashes. Require independent header page checks and wait-tree ownership.
- Link the [listener peer](listener-peer.md) to the prior selection and service endpoint. Preserve the distinction between successful transport and the resource lookup result. Keep local messages out of saved traces.
- Keep the [three runnable schedules](busy-worker.md) separate. Continue the deadline chronology only through the grid. Track the final outstanding USB log delivery across both fan selections and the new timer wait.
- Start [USB resampling](usb-repoll.md) with the prior pending delivery. Compare the engine lookup against both the earlier absence and observed registration. Keep modeled register values separate from live measurements.
- Link [engine calls](engine-service.md) to the previous handle and supervisor return. Keep service and filesystem payloads out of the trace. Count only observed clock deliveries toward the fan deadline.
- Keep [engine clock schedules](engine-clock.md) separate. Compare the first service send against the frozen run. Count only the grid toward the fan deadline and distinguish timer 47 by owner.
- Link [engine buffer fills](dvc-buffer.md) to the earlier region lookup and paired local transfers. Preserve the distinction between fan timer expiry, worker selection and PWM dispatch.
- At [beacon startup](beacon-start.md) distinguish the two timer 47 owners. Link repeated ERS reads to the original write in memory. Archive metadata only. Include the peer switch at operation 90 in the modeled clock chronology.
- Link [beacon worker lookups](beacon-retry.md) to the registered endpoint. Count 28 clock samples and distinguish parent timer 66 from fan timer 407 and power timer 47.
- For the [partition 44 client](network-client.md), distinguish an FYI mapping from a fresh read. Check both reference allocations, ordered exchanges and all 73 clock deliveries. An extra instruction slice must not advance the clock on its own.
- The [trial hook](worker-trials.diff) follows the network client diff only in exploratory mode. Apply the [identity experiment](worker-identity.diff) only after the trial prompt in the disposable tree. Keep scratch logs out of the bundle and record which state the parent retains.
- The [SNMP observer](snmp-log.diff) follows the network client directly. Keep the [SNMP trial hook](snmp-trials.diff) exclusive to the later trial mode. Record configuration equality without the payload and distinguish extra CPU slices from extra clock deliveries.
- Apply the [power wake observer](power-wake.diff) after SNMP. Preserve both synthetic cases and their five sample differences. Only the zero case accepts the [power trial hook](power-trials.diff). Separate the second child selection from execution in a trial. Use the [power monitor trial](power-monitor-trial.diff) only after the trial prompt. Its first board store has no modeled effects and the second must stop.
- The [scheduled monitor observer](power-monitor.diff) follows the zero power wake directly. Keep the earlier trial diffs out of that chain. Check each messaging worker against its current paired request. Apply [monitor trials](monitor-trials.diff) only in the corresponding exploratory mode. Apply the [API observer](power-api-trial.diff) after the monitor prompt. Use [cold API launch](power-api.diff) directly after the scheduled monitor instead for `--through-power-api`. Apply the [registration observer](power-registration-trial.diff) only after the API trial observer. Check both endpoint links. Use [cold publication](power-registration.diff) after cold API launch for the independent replay. Treat task selection, directory presence and HEALTH lookup as separate events.
- Follow the [fan power trial order](fan-power-trial.md). Reverse the late selector experiment before the sleep continuation. Verify both clients, reference ownership and store counts. Distinguish the release site from PWM and preserve the two-second timer. Track preemption during activation separately from entry.
- Apply the [sleep checkpoint](fan-sleep-checkpoint.diff) after cold publication. Apply the [queue observer](health-queue-trial.diff) only in the disposable tree at that prompt. Preserve the [independent checks](health-queue-trial.md) for referenced and direct views, new leaf allocation and directory links.
- Apply the [IML observer](iml-trial.diff) after the service observer. Change only the [GPIO sample](iml-high.diff) between cases and reverse it afterwards. Check the prior 21 turns separately from the [new recordings](iml-trial.md).
- Apply the [engine continuation](engine-resume-trial.diff) only after reversing the high GPIO case. Preserve the first 335 turns. Check the shared platform page and armed timer at each sample. Keep the isolated clear test separate.
- Separate [isolated fan output controls](iml-trial.md#what-another-fan-pass-could-establish) from scheduled evidence. Require actual channel stores before reporting PWM writes and separate those from thermal decisions.
- Apply the [populated volume branch](fan-volume.diff) directly after the reload observer. Check the [locked event 127 wait](fan-volume.md) separately from the empty branch’s event 126 and later fan worker. Preserve all three existing reload cases.
- The [populated continuation](volume-events.diff) applies after health-event-return with the original fan_volume.py helper. Preserve the earlier populated recording as a prefix and archive only the suffix. Keep the [release descriptor](volume-events.md) separate from the number of register primitives and the empty worker schedule.
- Apply [volume-wake.diff](volume-wake.diff) after volume-events. Preserve both occupied prefixes and [archive only the new observations](volume-wake.md). Distinguish logging a record from selecting a fan register. Compare timer deadlines with observed wake times separately.
- Apply [volume-retries.diff](volume-retries.diff) after volume-wake. Preserve the wait-three sample. Compare the [new suffix](volume-retries.md) to its own wake, registration and callback order. Keep the empty-table schedule independent.
- Apply [volume-stack.diff](volume-stack.diff) after volume-retries. The [stop at STACKVAS selection](volume-stack.md) precedes the next user instruction. Keep the monitored register model explicit and retain both log client orders in their respective checks.
- Apply [volume-naming.diff](volume-naming.diff) after volume-stack. Keep the two fork reports and control schedule separate. Preserve the [unanswered request and queued sender](volume-naming.md) at the SNTP lookup.
- Apply [volume-sntp.diff](volume-sntp.diff) after volume-naming. Verify the [queued parent and the two HEALTH exchanges](volume-sntp.md) against the populated schedule. Keep the sample immediately after the SMIF lookup separate from the later caller read.
- Apply [volume-smif.diff](volume-smif.diff) after volume-sntp. Keep the [paired CHIF observations](volume-smif.md) distinct from the empty schedule. Verify log identities against populated registration and stop before the device write.
- Apply [volume-chif.diff](volume-chif.diff) to the populated zero-input continuation with the shared CHIF and SMIF models. Keep the [layout comparison](volume-chif.md) after binding. Verify each reply and client resumption before claiming a completed channel.
- Apply [volume-interface.diff](volume-interface.diff) after volume-chif. Use this branch’s own handoff, guard both media replies and compare [the paired GPIO client](volume-interface.md) separately from the four queued callers.
- Apply [volume-peci.diff](volume-peci.diff) after volume-interface. Retain timer 47 and the final switch from partition 6, both indexed cases and all three byte cases. Keep the [device wait](volume-peci.md) separate from expiry and verify the platform reply before retaining lengths.
- Apply [volume-timeout.diff](volume-timeout.diff) after volume-peci. Keep the [callback recording](volume-timeout.md) linked to the device wait, GPIO receive and SMIF reference. Verify the stack translation independently of the virtual prefix and check the released table after cleanup.
- Apply [volume-fan.diff](volume-fan.diff) after volume-timeout with the fan, thermal and domain observers. Retain [three reports](volume-fan.md), check initial semaphore publication in the fresh log and compare the same four pages at the fan wait. Only the fan owns handle 87 there.
- Apply [volume-retry.diff](volume-retry.diff) after volume-fan and [volume-i2c.diff](volume-i2c.diff) after volume-retry. Preserve the populated [pair and queue order](volume-retry.md) and verify [the two transfers](volume-i2c.md) against the same objects. Compare the last three locks and table at both boundaries. Do not import a successful registration from the empty branch.
- Apply [volume-discovery.diff](volume-discovery.diff) after volume-i2c. For the [discovery comparison](volume-discovery.md), preserve the common requeue and cycle reports once. Verify both incoming prefixes and keep the two following five-second windows separate. Directory samples are observations at boundaries. Distinguish queue registration from an exact endpoint match.
- Apply [volume-return.diff](volume-return.diff) after volume-discovery on the indexed schedule. Keep the preceding zero control independent. Store the [poll reports](volume-return.ndjson.gz) with per-boundary snapshots distinct from scheduled events. Check transport and device status separately.
- Apply [volume-service.diff](volume-service.diff) after volume-return only on the indexed path. Keep the [four reports](volume-service.ndjson.gz) in order. Separate endpoint publication, client lookup and the mixed receive wait from host and power registration. Keep the modeled USB reads and discarded writes visible.
- For [index production](fan-index.md), distinguish captured channel primitives from the synthetic record stream. Record the stop before later queries and keep partial copies separate from publication.
- For the [fan deadline](provider-config.md#time-to-the-next-fan-retry), use the last observed clock delivery on the chosen schedule. Check intervening dispatches and rearming before reporting a remaining interval.

## Work Guidance

Read the relevant report and runner before changing a checkpoint. Reconstruct the baseline in scratch space. Document new modeled behavior, update the corresponding checker and keep the [reproduction commands](health-retry-clock.md) in sync.

## Verification

Check affected saved traces using the [local commands](README.md). For replay changes, run the affected checkpoint from a clean baseline and compare the fresh trace with its expectations. Report separately when only archived events were checked.

## Child DOX Index

No child guides.
