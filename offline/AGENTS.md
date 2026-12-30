# Offline experiments

## Purpose

Run repeatable comparisons of captured activity, stock ARM execution and candidate policies.

## Ownership

This directory owns the shell entry points, Python probes and helpers, trace checkers and standalone policy analyses. The [run guide](README.md) identifies the inputs and source tree for each command. The parent owns distributable archives.

## Local Contracts

- Keep `REPLAY_PYTHON` usable from scratch directories. Leave assertions enabled and preserve digest checks and nonzero exits on mismatches.
- The post-publication runner selects checkpoint prerequisites, copies helpers and applies ordered diffs to a disposable baseline. A new helper in this directory must also be available to the assembled run.
- For HEALTH service transfers, verify actual destination stores separately from the final descriptor count. Keep isolated record-table inputs out of the continuous replay.
- For same-partition event transfers, retain the namespace, descriptor, backing-page and completion checks even when both tasks share a virtual prefix. Retire pending entries only after verified completion.
- Run the [region comparison](../evidence/lifecycle/region-catalog.md) in the assembled host-monitor tree for all 26 runtime names. The [USB power extension](../evidence/lifecycle/uhci-power.md) adds MREXROM for 27. The [fan rearm extension](../evidence/lifecycle/fan-rearm.md) adds MRDVCCRC for 28. The [console extension](../evidence/lifecycle/console-start.md) includes MRVIDEORAM and MR800EF for 30. The unextended qualification tree has 12. Keep differences explicit and verify device behavior separately.
- For the [console workers](console_workers.py), verify all shared-window page entries before mapping the single read-only page. Follow the queue reference to its view and check all five stores before the semaphore wait.
- Keep the [two frozen listener controls and timed replay](check_listener_clock.py) distinct. The interrupt boundary is modeled. Verify the saved supervisor registers, prefix and queued work before accepting a switch. In [listener worker checks](check_listener_workers.py) distinguish a paired send from callback return.
- For the [listener peer](check_listener_peer.py), validate both lookup pages and the namespace extension before the first send. Record the reference once even when lookup and use occur in one turn.
- For [runnable clock delivery](busy_worker.py), verify the timer slot, wait link and saved contexts. Allow native supervisor calls to process queued work. Keep the instruction budget independent of the modeled clock and bound USB samples to observed reply resumptions.
- For [USB and media resampling](usb_repoll.py), verify task, PC, mapping and width per read. Correlate USB resumes with the previous outstanding log and allow intervening tasks. Check the provider worker against its live slot and earlier activation.
- For [engine exchanges](check_engine_service.py), distinguish the sender from the current task during the copy. Verify the reverse buffer order, complete destination pages and ordered stores. Count same-worker resumptions separately from switches.
- For [engine clock delivery](check_engine_clock.py), check the preceding task selection and the actual resume PC. Separate restarted calls from completed semaphore operations using the saved frame, depth and owner. Keep the earlier sampling intervals unchanged.
- In the [engine buffer observer](dvc_buffer.py), validate both region handles and every descriptor before exposing the first page. Check stores and reads against persistent backing. Keep modeled board writes separate from memory writes.
- For [beacon startup](check_beacon_start.py), bind each page to an observed allocation and native view. Verify the full coarse table with the flags for that mapping. Keep the pending webconfig reply separate from notifier selection.
- Check [split listener buffers](beacon_buffer.py) against both original stack pages. Verify native service references before associating a notifier request with its receiver and reply.
- For the [partition 44 client](check_network_client.py), bind the reference before its first send and verify it again when the scheduler collects the same turn. For a split reply, verify both saved cursors and all page fragments. Keep the [synthetic page tests](check_network_pages.py) separate from the native recording.
- Keep [worker trials](worker_trials.py) opt-in, bounded and offline. Verify the recording before forking. Reload only in children and reap each child. Check [copy-on-write isolation](test_worker_trials.py) after changes. A successful trial still requires independent cold verification.
- For the [SNMP continuation](check_snmp_log.py), resolve the provider worker against the messaging task activation and shared namespace. Validate both event descriptor types, the three queue stores and endpoint wait. The later trial mode checks both recordings before forking.
- For the [power wake](check_power_wake.py), check timer 47 in partition 20, both child selections and the first child wait. Vary only the three modeled GPIO bytes. Keep [isolated byte coverage](check_power_board.py) separate. The trial parent requires the zero case and both preceding recordings.
- Keep the [monitor device](power_monitor.py) local to the simulated power tasks. Distinguish the [scheduled IODSES wait](check_monitor_trace.py) from the [isolated successful wait branch](check_power_monitor.py). Require all four recordings before monitor trials. Compare the [API launch](check_power_api_trial.py) against the same recording in cold and trial runs. Verify [registration](check_power_registration.py) from cold startup and in the monitor child. Keep [isolated reply cases](check_power_api_event.py) separate.
- Check both [selector trials](check_fan_power_trial.py) against the publication prefix. Run the [synthetic lookup tests](check_fan_power_lookup.py) with the extended lookup witness. The [sleep continuation](check_fan_sleep_trial.py) requires the unmodified zero case and checks nested creator identity.
- The [service trial](../evidence/lifecycle/health-queue-trial.md) forks after all eight recordings match. Test [queue observation](check_health_queue_observer.py) in the assembled tree. Keep [isolated sizing](check_health_queue_fill.py) separate from the [scheduled stores](check_health_queue_trial.py).
- For the [resumed engine](engine_resume.py), retain the previous buffer contents and verify both pages. Use the latest scheduler switch in the trial child and [check all three segments](check_engine_trial.py) against a fresh log.
- Use the [isolated IML probe](check_iml_monitor.py) only for constructor and queue arguments. The [scheduled comparison](check_iml_trial.py) requires both GPIO cases, the earlier producer page, published endpoint and original timer deadline.
- In the [isolated output probe](check_fan_output_count.py), vary mode and channel count independently. Preserve byte-store and cache checks. Keep synthetic channel data out of startup.
- The [populated branch](fan_volume.py) follows the reload observer and uses [unindexed records](fan_records.py) without isolated duty or group markers. Keep the empty controls unchanged and verify native writes, backing pages and lock ownership through the [event 127 wait](check_fan_volume.py).
- For [populated event checks](check_volume_events.py), compare the original cold digest and full occupied prefix. Distinguish direct transfer, later receive and queued submission. Check the channel descriptor at both the third build and release against the same physical register records.
- The [populated wake observer](volume_wake.py) checks the sleeping provider and compares transferred records to physical HEALTH pages. Keep payloads out of the schedule. [Match all 30 exchanges](check_volume_wake.py) by offset, nested event and reply mapping before checking timer reuse.
- For [later populated retries](check_volume_retries.py), use the original I²C pair, the observed registration interval and each actual timer frame. The empty replay checks interrupted lookups separately. Verify the region store in both schedules.
- [Populated STACKVAS checks](check_volume_stack.py) reuse the log, ROM and lookup checks with schedule-specific ordering. Keep the empty schedule’s partial transfers and extra reload checkpoints as controls. Verify the whole table at each HEALTH wake and at selection of the network parent.
- In the [populated naming comparison](check_volume_naming.py), share the constructor and queue checks with the empty path. Check the distinct control schedule from the same fork and distinguish the queued sender from the delivered request still awaiting a reply.
- The [populated SNTP continuation](check_volume_sntp.py) shares descriptor and timer checks with the empty path. When a client uses its new handle before switching, record the binding at directory completion and validate the same binding when collecting the turn. Keep both schedules’ SMIF stopping points distinct.
- For [populated SMIF retries](check_volume_smif.py), verify the synchronous caller read in the same turn. Use the original populated queue mappings and endpoint. Check both CHIF cases independently before comparing them. Retain only lengths for xeplat message bytes.
- The [populated CHIF checker](check_volume_chif.py) shares handler and SMIF validation with the empty schedule. Check direct and queued traffic against the correct schedule. Compare all index samples to the original release and retain both layout outcomes.
- The [populated interface checker](check_volume_interface.py) passes its own SMIF observations to the shared child checks. Track the third outstanding media send, GPIO timer and paired VRD request separately from the waiting HEALTH request.
- For [populated GPIO and PECI](check_volume_peci.py), verify the GPIO clients against the previous paired receive, track the busy clock separately from timer 47 and check caller loads before child dispatch. Compare the device reference and table at the IODPECI wait. Do not apply the empty branch’s BLACKBOX order.
- For the [populated timeout](check_volume_timeout.py), link the [notification](peci_notification.py) to the SMIF handoff and check the live simulated slots before and during pairing. Run [the endpoint tests](check_peci_notification.py) against the assembled sources. Keep time advances and transfer counts specific to each schedule.
- For the [populated fan worker](check_volume_fan.py), link both callbacks to the physical stack and CHIF clients to their earlier publishers. Check all 14 record stores, the separate range counts and continued ownership of 87 at timer 407. A table store is distinct from PWM dispatch.
- At [fan rearm](check_volume_retry.py), match [both I²C observations](volume_retry.py) to the earlier request and timer. Run `check_volume_retry_queue` with the assembled imports. In the [reply trace](check_volume_i2c.py), distinguish the paired EEPROM client from the queued clock client, the transport return from device status and the fan timer from the parent timer. Only omit a preceding direct switch in the dispatch checker when resuming from Idle and independently checking the first task.
- The [index test](check_fan_index.py) supplies an unindexed record stream. Let stock HEALTH write all counts and offsets. Keep the [reader](fan_platform.py) restricted to the observed request formats and in-memory data. Retain missing and partial-read controls.
- For [IP-to-ROM transfers](../evidence/lifecycle/ip-return.md), distinguish the invoking task from the task selected during the kernel copy. Validate both owners and backing pages before admitting a mapping.
- For [hostService](power_host.py), verify reciprocal endpoints, descriptor ownership, backing pages and ordered stores in both directions. Retire pending events only after observed completion. Keep [USB inputs](power_gpio.py) explicit and reject additional accesses.
- At [USB startup](uhci_power.py), verify the scheduled child and its device or event wait. Keep the [volatile EXROM copy](exrom_transfer.py) separate from DRAM aliases and check all source pages and stores. Compare [power delays](power_delay.py) with the fan timer only on the same clock.
- For the [USB listener](usb_listener.py), verify the semaphore behind each reference and the exact CD-ROM access sequence. Bind both IPC replies to their sender and receiver records. Keep deadline checks scoped to the selected checkpoint.
- At the [keyboard checkpoint](../evidence/lifecycle/usb-keyboard.md), distinguish pending InetServer records from callback completion. Retain native region and semaphore evidence across queue removal and registration. Bound instruction continuations to observed PCs.
- At fan rearm, retain the timer record across expiry and both fan selections. Check shared queue identity through the physical page and owning reference links. A view ID need not be a local handle.
- For [DVI services](../evidence/lifecycle/dvi-services.md), verify the original verb, released slot, retained peer and directory tag. Keep paired blocking sends distinct from completed local exchanges.
- For [service publication](../evidence/lifecycle/service-post.md), validate both directory pages and distinguish whole-page comparisons from individual store checks. For [monitor calls](../evidence/lifecycle/task-monitor.md), compare declared length with receiver capacity and track the original receive through reposts. Keep payloads, paths and payload digests out of these traces.
- For the [scheduled USB diagnostic](../evidence/lifecycle/media-resume.md), validate both device pages and the native flag stores. Keep the selector fixed across the two USB samples. The separate media-byte test controls the initial value and the first poll independently.
- The [media poll](../evidence/lifecycle/media-poll.md) runs on the zero USB branch. Continue [discovery](../evidence/lifecycle/discovery.md) only on the waiting sample. Check region ownership before the first store and the full page after clearing. For [ERS](../evidence/lifecycle/ers-storage.md) verify local slot ownership and reciprocal endpoint identity before recording a client binding.
- For [ERS readback](../evidence/lifecycle/ers-readback.md), compare completed bytes with the original submissions in memory. Validate source and destination page boundaries independently. Keep the scheduled helper outcome separate from the isolated probe.
- Bind [ERS transfers](../evidence/lifecycle/ers-services.md) to both endpoint owners and the specific source page. Identify pending OEM clients from the paired request. For the console continuation, keep the synthetic byte separate from the later shared-window mapping and verify queue handles against the directory.
- For timer callbacks, compare the saved register block and surrounding stack page. Distinguish the frame address from the aligned dispatch SP. Preserve earlier call-site restrictions when adding worker delays.
- Keep standard-library trace checks usable without importing Unicorn where currently supported. Preserve the distinction between inspecting a recording and executing guest instructions.

## Work Guidance

- In the [power wake probe](check_power_sleep.py), restore the pre-sleep caller context before exercising the continuation. Keep synthetic table cases on separate mappings and out of scheduled startup.

- Follow the existing checkpoint dependency order in `verify-health-retry-clock.sh`. Reuse native task and object identities across dispatches. Label every synthetic input and any provisional service behavior.
- When extending the replay, read [the lifecycle evidence contract](../evidence/lifecycle/AGENTS.md). Update the runner, matching checks, artifacts, reproduction directions and affected bundle together.
- Use the current checked-in archives as regression references. Investigate divergences before updating expected results.

## Verification

From the root, select the affected [runner](README.md). Run `bash -n` on changed shell scripts. For policy work, run `python3 -B -m unittest discover -s offline -p 'test_fan_hold.py'`. For startup work, check the relevant archived trace and its predecessor, then compare a fresh run where the pinned inputs are available.

## Child DOX Index

- [qualification/AGENTS.md](qualification/AGENTS.md) covers ARM execution, kernel models, thermal workers and compiled policy checks.
- [recovery/AGENTS.md](recovery/AGENTS.md) covers file identity and approved byte ranges.
