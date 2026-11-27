# HEALTH application emulation, stock CP046020

## Startup boundary

The startup probe joins all 64 HEALTH region descriptors to their backing information. It maps the 17 segment-backed entries at their partition-local addresses, including five RX segments. It loads file bytes, zero-fills the remainder and leaves the 47 entries without segment backing inaccessible. The RW model strips execute permission from data. This is a single-address-space experiment. Cross-partition alias coherence and effective kernel permissions remain unverified.

The stock boot table contains 49 initial-task records. Record 7 names `Initial` and the build path `C:\ilo4\r277\health\bin\health.elf`. Its partition is 8 and its entry is 0x10000, inside HEALTH RX text. HEALTH local object 4 contains the triple (4, 7, 0). Across the nonzero partitions the index in the fourth local object follows the initial-task record. These independent associations support object 4 referring to this partition's initial task. The emulator now derives the entry from the named record. Kernel dispatch, initial SP and launch-register contents remain modeled.

The ARM entry saves incoming R0–R2 and forwards them to runtime initialization. A paired run with integer tags 17, 34 and 51 in those registers reached the same first syscall as the zero-argument run. All 55,386 instruction addresses matched. The temporary stack still comes from the fixture. This tests control-flow sensitivity only up to that first call. The tags are diagnostic inputs and give no evidence for the real launch values.

The stack source is now resolved in the startup-boot-stack run. Word 2 of the 64-byte initial-task record indexes a region within that task’s partition. Across all 49 records the region’s program header matches exactly one writable, zero-initialized stack section by linked address and extent. For HEALTH the chain is task 7, partition 8, region 5, program header 138, section `.health.Initial.stack`. It supplies 20 KiB at 0x152000–0x157000 (exclusive upper bound). This run uses the existing metadata-mapped region and omits the synthetic mapping. The launch SP and the bounds returned by the modeled operation 104 still depend on assumptions about kernel launch.

With SP at the top, eight bytes below it, or 64 bytes below it, all 57,796 instruction addresses through submission of the first child frame matched. The observed low-water mark was 864 bytes below the chosen launch SP in each run. The submitted frame moved with the parent SP. The child’s requested entry and its separately prepared SP stayed the same. The SP extrema describe this startup prefix. They do not measure worst-case stack usage over the worker lifecycle. [Stack checks](evidence/lifecycle/initial-stack.json)

### First INTEGRITY service

The first supervisor call executes in the shared library on behalf of libc startup, before a fan task constructor runs. Libc supplies the fixed local object value 4, stores it in its runtime data, and passes the address of a one-word output on its stack. The API wrapper selects operation 30. At the kernel boundary R2 is the wrapper caller's return address, 0x17a01dc. On return, the generic wrapper copies R3, R5 and R6 into a three-word scratch area. The operation-specific wrapper exposes only its first word to the libc caller. R0 carries status. A nonzero status makes the wrapper clear the output. Libc checks status and discards the stack slot.

This establishes a task-object operation with one visible result used during runtime initialization. The kernel-body experiment below identifies the operation and its output. The public API spelling and the complete kernel admission rules remain unverified. Operation 29 has three outputs and a different wrapper. The presence of GetTaskStatus strings elsewhere cannot identify operation 30. The separately observed child creation uses operation 24. The object-table link establishes a plausible target for operation 30 without implying that it creates a task or performs a side-effect-free query.

The ordinary startup run stops before supplying any response. The separate startup-error run injects status 1 and a distinctive first output word solely to exercise error handling. Stock ARM clears the result word and enters libc's error handler after 55,402 instruction events. The diagnostic stops at handler entry. It does not claim that a real kernel would reject object 4. No run from the initial task has yet reached fan registration.

### Constructor to first worker wait

A separate run starts at the fan creation site using the existing selector-0 constructor fixture. Its services supply storage, task handles and the creator timer. Stock code issues operations 45, 24, 33 and 46, requesting child priority 127 and passing the modeled timer through. The fixture also supplies successful setup calls as documented in the task-timeslice harness. This evidence is independent of the unanswered startup syscall.

On the same machine, the new dispatch adapter reads the child PC and SP from the context stock prepared. It supplies a fresh register context with that SP and executes the child entry. The fan runs its own prologue, calls a modeled logging service, then issues semaphore wait 153. **The child reads handle zero** because this fixture did not run HEALTH semaphore initialization. The prototype stops there. The 515 instruction events cover the constructor fixture and child prefix together. Fan entry and stack come from the native context builder. Dispatch, remaining registers, allocation and kernel scheduling are modeled. The separate 25-pass thermal fixture remains the lifecycle baseline.

### Stock kernel contract and continuous startup progress

Operation 30 queries the processor class on the initial-task object. The stock normal kernel's supervisor dispatch checks the local object and runtime type. Its operation-30 descriptor requires type 6 and routes the caller's output slot to a routine that reads CP15 MIDR and classifies its masked part number. The successful handler writes one word and returns status zero. It also reads current-context bookkeeping. The handler contains no allocation, enqueue, priority update, or child registration. Kernel exception entry, dispatch admission, optional outer bookkeeping, and context return are separate from this handler-body result. Runtime type 6 and boot descriptor kind 4 use separate numbering.

The optional stock-kernel verifier follows the pinned dispatch row and runs the handler at its linked address in Unicorn. It supplies a readable current-context record and observes every guest store outside the stack. For the default emulated CPU, ARM926 and ARM1176, respectively, MIDRs 0x412fc0f1, 0x41069265 and 0x410fb767 returned classes 0x180b, 0x180f and 0x180b. Each run returned zero status and wrote just the expected output word. The classifier in the application model uses the emulated processor's MIDR. HoloShed's physical MIDR was not measured.

```sh
python -B offline/qualification/verify_processor_query.py /path/to/stock/firmware.bin
```

| Run from the metadata entry | Last observed operation | Interpretation |
|---|---|---|
| startup-cpu | Object 2, operation 7 at 55,533 instruction events | Firmware consumed the processor-class reply and requested region information. The application models successful local-task admission. Boot object 2 names a region in partition zero. The runtime binding and resulting status on this launch remain unverified. |
| startup-region-accepted | Object 4, operation 162 at 55,737 events | The model grants the query using base 0xc3000 and length 0x80000 read from partition zero's region descriptor. Stock libc enters its error handler with status 1 before issuing the next kernel request. Whether that error handler ultimately returns is unresolved. |
| startup-region-error | Object 3, operation 72 at 55,573 events | Experimental rejection of the object-2 query leads to a query on StandardTick. At this call site libc routes a successful region query to error handling. Copying a base and length from another partition would therefore be an unjustified default. |
| startup-clocks | Object 4, operation 94 at 57,082 events | Experimental region rejection and successful class-zero replies on StandardTick and HighResTimer let libc allocate four semaphores through operation 93. These are runtime allocations. The fan synchronization initializer and fan constructor have not been reached on this trace. This run stops before answering operation 94. |
| startup-file-absent | Initial task operation 34 at 57,237 events | An absent executable record returns status 135. Libc continues into a timer read and a task-bounds query. This trace supplies the existing timer fixture and the bounds of the simulated stack. No child creation was observed. |
| startup-name / startup-name-absent | Operation 33 on child 276 at 57,525 events | The full write leads to priority 190. Removing name storage leads to a different branch and a priority request of zero. |
| startup-boot-stack | Second operation 179 at 57,796 events | The parent uses the named 20 KiB stack. The submitted frame resides inside it and the child stack is disjoint. |
| startup-timer | Operation 179 at 57,753 events | The child inherits timer zero and libc submits the 512-byte stack bounds. The caller then issues its first 16-byte setup request. |
| startup-first-packet | Second operation 179 at 57,796 events | The initial task prepares a child frame containing the requested entry and aligned initial SP. The model stops at submission. |
| startup-priority-127 / startup-priority-255 | Operation 33 at 57,548 events / operation 46 at 57,551 | The lower ceiling rejects priority 190. The higher ceiling admits it and libc proceeds to timer setup on the child. |
| startup-transfer | Operation 92 on the first child at 57,501 instruction events | The first scheduling transfer updates the two modeled task records. The initial task continues into a request that depends on the child’s backing storage. |
| startup-child | Operation 35 on the first child at 57,465 events | Firmware requests creation of `AspaceErrorHandler`. The persistent object model allocates the child and companion handles. The parent then requests a scheduling transfer. Child context preparation and dispatch are still pending. |

The stock operation-7 handler ran separately with three synthetic runtime objects. Varying the address and length independently changed the two output words accordingly, and each invocation returned status zero. This verifies the admitted handler body. It does not establish that the loader binds HEALTH object 2 to an admissible region object. The two startup experiments now isolate that question from the result-copy semantics. Subsequent task scheduling and normal clock lookup cannot be inferred from the accepted run.

The operation-94 kernel-body test runs four size-only requests. An absent backing pointer or a zero backing length produced status 135. An offset beyond the file produced 133. With a valid record, a null destination and offset zero, the handler returned the supplied file length, 35, and success. The stock libc error-name lookup identifies 135 as `ExecutableFileUnknown` and 133 as `ArgumentError`. These distinctions establish how the handler treats supplied task records. Which record the loader installs remains open. The exploratory run shows that an unavailable file need not end this stage of libc initialization. It does not establish that HoloShed starts in this state.

The stock operation-34 handler returned two words from the task state. Three executions varied the fields independently and preserved a guard word between the caller's output slots. The loader's assignment of those fields to the initial task remains unknown. Four exploratory startup runs supplied the pairs (127, 1), (255, 1), (127, 255) and (255, 255). All reached operation 24 from the metadata-selected HEALTH entry without jumping to a constructor. The creator supplied the name `AspaceErrorHandler`, entry 0xb2ee4, priority request 190, and stack request 512 bytes. The parent field pair affected the next operation: 35 targeted the newly allocated child, named the parent as source, passed the first scheduling word through, and supplied 1 as the second word in all four runs. The observed first child precedes the fan task. Nothing in this trace establishes an effective scheduling priority or that the child has run.

The object namespace keeps distinct task and semaphore records. The allocator reserves static HEALTH handles, records the allocating task, and issues unique fixture handles. Creation sets the parent, the priority setter updates the child, and dispatch records the guest-built entry and SP. The model retains the companion handle on its child. The paired kernel replay below checks its creation and lookup. The uncontended semaphore model records ownership. Contention, priority inheritance, destruction and native scheduling are outside this test.

Operation 35 has side effects on both tasks. Seven stock handler-body tests compare the entire fixture object and record area before and after each call. For an unqueued parent at (127,1) and a fresh unqueued child with zero fields, a request for (127,1) gives the child (127,1) and leaves the parent (127,0). Existing child allocation at the same first value contributes to the available amount. A request at a lower first value leaves the tested parent allocation intact. Rejected requests returned 26, 27 or 61 with identical task records. The startup continuation models only the first fresh-child case. Other queue states, the initial boot values, and the child's actual record defaults remain open.

All four parent fixtures next reach operation 92 on the child. The caller supplies the 18 bytes of `AspaceErrorHandler`, length 18, and offset zero. Its stock handler returns 131 for an absent backing pointer and 133 for an offset beyond the recorded extent. Both cases preserve the observed caller and task data. The startup-transfer baseline stops before replying. The following runs exercise the storage layout and the caller’s two branches.

The creation call supplies sizes 18 and zero. The stock operation-24 constructor prepares inline buffers after the task record. Four executions of its layout instructions independently varied both sizes. A nonzero first size installs its pointer and capacity and reserves a terminator before the second buffer. The harness supplies the child object and handle. The full allocation path and dispatch adapter remain outside the executed constructor block. Two executions of the operation-92 return path verify the advanced caller pointer, remaining byte count, updated offset, stored length and terminator after full and partial copies. The copy itself remains modeled. The startup-name fixture supplies a completed caller-to-task copy and records the stored name with its terminator. The counterfactual missing-storage run returns stock status 131. The two paths reach the same subsequent service with different operands, so the common service number alone would conceal the error.

The successful name path requests operation 33 with operands (190,1,0). The admitted stock handler on an unqueued child with ceiling 127 returns 26 and preserves the record. With ceiling 255 it returns zero, keeps the transferred ceiling and allocation, and sets both active and effective scheduling fields to (190,1). In the continuous run libc responds to 26 by requesting priority zero. On success libc requests operation 46 on the child. These runs distinguish the parent fixtures behaviorally. The observed 190 supplies a lower bound for this successful path. It does not establish 255 as the boot value. No child has been dispatched in these traces.

Operation 46 accepts (0,23000) in slot zero for a caller with that same timer. The stock handler retains the two words and computes a separate scheduler value of one. Tests execute the native conversion with a zero-initialized conversion cache and compare the complete child record. A larger interval and a zero interval returned 28 with this caller timer. A negative first word returned 33 and index five returned 32. Slot one bypassed this conversion. These results describe kernel accounting. They do not measure the physical duration of a fan update.

Operation 105 publishes the lower and upper bounds and copies the upper bound into a third field. Operation 104 reads the pair back. Three handler-body round trips cover ordered, equal and reversed inputs. On the continuous trace the resulting bounds span 512 bytes. Libc then submits operation 179 with (384,40,0,0). Its stock handler on a free request record and directly mapped caller buffer changes the final word to one, leaves the child record unchanged at return and retains two changed request-record fields. An already-linked request record returns 78 and preserves the fixture data. The startup continuation assumes a free record and the direct mapping. It models the final effects and excludes kernel interleavings during the call.

After that reply, stock libc reaches the same context submission site used by the separate fan constructor fixture. Here the target is the error-handler child, handle 276. The entry is 0xb2ee4, exactly the function requested by the initial task. Initial SP is 1405568, four bytes below the upper bound and aligned to eight bytes. This frame is the buffer for the second operation 179, beginning (257,40,0,0). This application-only baseline stops before kernel acceptance. The paired application/kernel experiment below continues from this point.

For the two clock queries, the stock operation-72 handler reads bits 5–7 of the word at clock-object offset 0x1c. Sixteen handler runs covered all eight results with neighboring bits clear and set. The complete exploratory startup path was rerun for all 64 pairs of successful replies on StandardTick and HighResTimer. Every run had the same instruction-address sequence through the second operation 179, timer result, allocated semaphores and observed child frame fields. The installed clock classes and admission of the requests still require independent evidence. Within this trace the choice of class zero no longer determines whether libc reaches frame submission. Run `python -B offline/qualification/check_startup_clocks.py /path/to/app.elf` to repeat the comparison.

### First child context acceptance

The paired replay uses the pinned stock ELF and normal kernel. On the boot-declared parent stack libc submits eight 16-byte records and references one additional word. The kernel fixture executes both operation-179 requests in sequence on one pair of task and request objects. The first request predates construction of the frame, so the experiment restores the later captured caller stack before submitting the second request. The application consumes the second reply produced by the real handler.

A zero-initialized kernel page gave a misleading result. The handler returned success and marked every record complete, yet the saved PC and SP were both zero. Running the stock context-table initialization loop first produced distinct saved fields. The child then retained entry 0xb2ee4 and SP 0x157280, and the link and startup register values matched the submitted frame. The test checks the caller stack outside the reply and verifies that the request detached from the child.

The parent continues to operation 52 on child 276 after 57,980 application instruction events. Its raw operands are 4, 1405572 and 1. The stock handler stores the upper stack bound in the saved R4 field. A comparison of the whole child record confirms that the previously saved PC and SP survive this call. The parent then reaches operation 116 on child 276 after 58,028 instruction events. The continuation stops there. The trace records application instructions and service boundaries. Kernel execution is checked separately through the saved record and reply. Request ownership, the direct caller-buffer mapping, initialized task fields and the absence of concurrent scheduling are fixtures. Child dispatch, resumed CPU status and creation of the fan worker from continuous startup remain unverified.

Run `bash offline/verify-lifecycle.sh /path/to/app.elf /path/to/stock/firmware.bin` with the replay Python environment to compare the summary and event stream. [Frame and reply](evidence/lifecycle/accepted-frame.json) · [Application trace](evidence/lifecycle/accepted-frame.ndjson.gz)

### Child companion lookup during startup

Operation 24’s constructor requests a second object of kernel class 5. In the paired replay the allocator supplies an indexed slot. The stock constructor initializes it, sets its state byte to 71 and moves it onto the child’s list. Operation 116 on child 276 follows that link and looks up the object in the modeled caller namespace. It returns the same companion handle, 277, that the creator received. The fixture supplies the slot allocation and namespace layout. The list operations, lookup and libc branches execute stock instructions.

Clearing just the child list head immediately before the query returns status 224 and leaves the initially zero output word untouched. The parent takes its error path to operation 162 on itself after 58,227 instructions. With the link present, the parent issues operation 57 on the child and operation 133 on the companion. The first stores the supplied libc address and sets an adjacent word to one. The second requests the value one already present in the constructor-initialized byte. The native handler returns success, preserving the entire companion record. The parent reaches operation 141 on child 276 after 58,228 instructions. Neither path dispatches a child. The near-identical instruction counts illustrate why the target object and operation are both needed to identify progress.

On the linked path, libc supplies 0x1782f3c and 0x1782f48 to operation 141. The stock handler stores the pair at child offsets 0x60 and 0x64. The full child record matches the predicted result. The role of those addresses at dispatch remains unverified. Operation 137 then clears bit 8 of the child flags with mask 256 and replacement bits zero. The fixture starts with zero flags, an empty queue link and task state 4. The native handler returns zero and leaves the child bytes unchanged under those conditions. Other task states can enter list-management paths. The replay supplies the initial state and does not qualify those paths.

At instruction 58,461 the linked path requests operation 58 on local object 1. The kernel descriptor uses adapter 24 and class 3. The HEALTH caller supplies two destinations and zero flags for both ends. The wrapper saves the destinations across the supervisor call. The stock handler compares the target backing pointer to the current task’s address space. With three available 64-byte records, it removes the first two from the space’s free list, marks each class 2, writes reciprocal pointers and returns two handles through its output words. With a different target backing pointer, it returns 96 and leaves the free list, records and output sentinels intact.

The fixture supplies object 1’s binding, a three-slot free list, and the supervisor argument/return adapter. It models the initial task in the same address space used for indexed object handles. This matters earlier in startup: operation 179 now executes the kernel’s page lookup for the five boot-declared initial stack pages in the companion runs. The fixture supplies page entries, the current space and translation slot zero. The physical kernel’s chosen page entries and slot remain unknown.

The application wrapper publishes handles 278 and 279. At instruction 58,487 both still occupy their respective caller destinations. The parent then requests operation 54 on child 276, AspaceErrorHandler. Stock operation 54 changes the child's state from 4 to 0 and returns success. Its companion appears at both child offsets 0x118 and 0x124. The fixture supplies the reciprocal class-six task-object link as written by the stock constructor.

### First scheduling decision

The replay runs the stock queue initializer. It clears the priority bitmaps, initializes both sets of 256 queues and selects the initial empty queue. The fixture admits just the executing parent to the ready queue with effective weight one, then consumes its initial reschedule notification. The child enters through its own operation-54 activation. The native queue links, both bitmap levels, selected queue and reschedule flag are checked independently. The parent scheduling ceiling remains 255 in both runs. Its assumed effective priority is the only changed input.

| Parent effective priority | Stock decision after child activation | Next observed application request |
| --- | --- | --- |
| 255 | Both tasks queued. Parent remains selected, no new reschedule request. | Parent requests operation 116 on itself at instruction 58,588. |
| 127 | Both tasks queued. Priority-190 child selected, reschedule requested. | Child requests operation 63 on itself with first operand 2 at instruction 58,522. |

The child-selected run saves the parent at its syscall continuation with status zero. A modeled switch loads the child's saved PC, SP, LR, R4 and R5 from the persistent kernel record on the same application machine. Other registers use the launch defaults. The child executes 35 ARM instructions from its constructor-supplied entry before the next kernel boundary. Operation 63 consumes the remaining free slot. The stock handler places class-five object 280 on the child’s list with state byte 76 and the supplied value 2. The application publishes its handle on the child stack. Operation 59 on that object then resolves peer 279 from the parent’s earlier operation 58. It links the request to the peer and retains the child’s stack argument and effective priority 190.

For operation 56 the kernel needs both the current task and its current request. A replay of the stock dispatch instructions at 0x2009f05c–0x2009f06c reads the selected task’s field at offset 0x118, clears its tag bits and publishes the result. The resulting pointer addresses the child companion. The fixture supplies the selected task, address space and scheduler registers. On the observed wait with operand 1 and an empty child event list, the native handler leaves both output sentinels untouched, changes child state to 21 and selects the parent. A zero handler status alone would not justify resuming the child.

The emulator retains the child's register context at the uncompleted application wait and restores the original parent registers and modeled kernel bookkeeping. All 101 subsequent parent instruction addresses match the uninterrupted run through operation 116 on the parent. The run totals 58,718 application instructions, including 130 executed by the child. Physical scheduling order, native exception return, delivery of a future event and continuous creation of the fan worker remain open.

Both runs assume the parent's effective weight remains one after the earlier allocation transfer and that no other partition competes for the CPU. The archived HEALTH initial-task record has several words equal to 255, but their relationship to the initial effective priority has not been verified. Neither trace establishes elapsed time or the scheduling order on HoloShed. [Child-selected trace](evidence/lifecycle/companion-child-selected.ndjson.gz)

The two-input lifecycle verifier replays and compares both cases. [Kernel and application results](evidence/lifecycle/companion.json) · [Linked trace](evidence/lifecycle/companion-linked.ndjson.gz) · [Missing-link trace](evidence/lifecycle/companion-missing.ndjson.gz)

The **sync-child** fixture joins three stock code paths in one machine. Its first two allocation requests return 272 and 273. ARM instructions publish them separately into the service and fan slots. The fixture then selects the fan constructor by PC. Its native create call produces child 274 under initial task 4, and its native priority request sets 127. The child reads 273 from the fan slot, acquires it, and resumes at 0x39118. The service semaphore remains free. No fixture writes either handle into its publication slot. The fixture selects the initializer and constructor boundaries explicitly and supplies dispatch. This proves the publication-to-wait data flow. It leaves the continuous initial-task-to-constructor path open.

Native scheduling and timing qualification remain pending. The next evidence needed for that path is how the loader instantiates object 2 and the two named clock objects, and whether the initial task receives executable-file backing. The baseline, processor-query continuation and exploratory continuations have separate summaries and traces.

## Persistent worker result

The independent worker fixture ran 25 scan/fan/report cycles in one Unicorn instance. The fan enters the real worker once, saves its context at each modeled sleep, then executes the stock loop-back and next pass. Each pass issues six writes through the stock dispatcher. The report body reads the three rear command caches on its own stack. The scan body executes between passes and retains its scan count, fan health and fault state. The worker fixture uses the established relocated test mapping and synthetic platform records. Its memory layout is separate from the startup probe.

Virtual time follows the capture timestamps over 301 seconds. At each timestamp the schedule is scan, fan, then report. The fixture supplies a ready scan and a report request each time. It invokes those bodies directly. The fan resumes after the sleep call. Real wake times, task priorities under contention, kernel task creation, report transport and continuous scan/receive-loop execution remain unqualified. The scenario clock describes observation times. It cannot measure native pass frequency or predict a five-second hold.

Two post-acquisition PCI temperature fields feed their captured linear segments and per-channel group weights. The six register descriptors come from the archived platform diagnostic. PWM observations are withheld from selection. The other thermal inputs, particularly CPU 2 PECI, are absent. The fixture models an unavailable notification transport and uses the existing scan service substitutes for acquisition, logging, publication and successful semaphore calls. Physical register acknowledgments, tachometer response and airflow are outside the model.

| Channel | Exact issued PWM matches / 25 |
|---|---:|
| 1 | 16 |
| 2 | 25 |
| 3 | 24 |
| 4, 5, 6 | 24 each |

137 of 150 observations match. All 75 rear cache reports agree with the corresponding simulated register writes. The largest mismatch count is on fan 1, which has known winners outside the two modeled zones. Sensor acquisition and PWM reports also have sampling skew. These data cannot attribute each mismatch individually. The separate one-second PWM capture brackets transitions in a different session and supplies no synchronized temperature series for this comparison.

In the injected fault run the second scan asserts blowout. All six channels issue 160, and the rear report returns 160 for each. The third scan clears the fault and the rear commands return to 110. These are simulated fault events. The recorded HoloShed PWM values remain the ordinary-run oracle.

### Independent SGEMM and inference captures

The workload replay starts one persistent stock worker per recorded session. At each observation it supplies the archived PCI 3 and PCI 6 temperatures and runs one scan, fan pass and rear cache report. Both PCI 3 segments are present simultaneously. Stock ARM selects the segment at their shared 30°C boundary. The input curves and channel weights come from the earlier fixture. Per-fan PWM readings, GPU temperatures, workload phase and host telemetry supply no input to selection.

Every 120th healthy scan, the stock scan worker clears the change word and publishes three type-4 sensor messages for record indices 0, 1 and 2, followed by one type-8 summary for index 0. The fixture checks these IDs and still checks ordinary fault publications between refreshes. This period is measured in simulated scans. The schedule uses the archived observation times, so its elapsed time cannot establish a native polling period.

The result file gives signed errors (observed PWM minus simulated register duty) by phase and physical fan. It also counts observed changes, simulated changes and same-direction changes in the same sample interval. Repeated stable observations count toward duty agreement. Sequential sensor and PWM reads and the unknown phase of the real controller limit timing comparisons. The replay compares controller outputs and excludes GPU junction heating, airflow and fan RPM.

| Archived session, including baseline and cooldown | Exact PWM readings | Observed changes | Simulated changes | Same-direction changes in the same sample interval |
|---|---:|---:|---:|---:|
| SGEMM | 3,442 / 3,870 (88.9%) | 252 | 554 | 94 |
| Qwen FP16 | 2,738 / 2,880 (95.1%) | 97 | 166 | 26 |

During the 132 sustained SGEMM samples, rear fans 4–6 matched on 118, 118 and 119 samples. During the 150 inference samples all three matched on 145. In the full SGEMM session fan 4 changed 34 times while the simulator changed it 80 times. Exact-duty agreement is considerably stronger than transition-time agreement. The largest within-row spans between a PCI reading and fan measurements were 1.22 seconds and 1.58 seconds for the two sessions. Other native control inputs and actual pass timing remain unresolved. These errors limit use of this fixture for qualifying five-second damping.

The command below reruns both complete sessions from the archive. It also checks the periodic scan when it coincides with fault entry or recovery.

```sh
python -B offline/qualification/check_workload_replay.py /path/to/app.elf > /tmp/workload-comparison.json
diff -u evidence/lifecycle/workload-comparison.json /tmp/workload-comparison.json
```

## Reproduction

Extract the lifecycle bundle and run the following with Unicorn 2.1.4 installed in the selected interpreter. Supply the pinned stock ELF separately.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-lifecycle.sh /path/to/app.elf
```

For detailed traces, run the CLI directly.

```sh
python -B offline/qualification/health_lifecycle.py workers --elf /path/to/app.elf --out /tmp/health-observation --trace peripheral branch stack
```

Additional modes are startup-cpu, startup-region-accepted, startup-region-error, startup-clocks, startup-file-absent, startup-child and sync-child. The original startup, startup-tags, startup-error, constructor and workers modes remain available. The workers mode also accepts --fault. The bundle includes gzip-compressed instruction and task/service traces for the startup and constructor experiments in evidence/lifecycle. The verifier compares them event by event. A task event records initial-task selection or modeled child dispatch. Kernel events record the boundary PC, object and operation. Startup events also include R2 and R3. Constructor service addresses identify the supervisor instruction, while startup service addresses identify its continuation. Each event contains virtual milliseconds, task, event type and numeric operands. Instruction and basic-block events record address and size. Consecutive blocks within continuous execution expose taken edges. Stack events give PC and SP. Memory events give PC, access kind, address, width and Unicorn's write-value argument, which has no read-value meaning. Peripheral events give physical fan number and raw commanded PWM. Full instruction and memory streams can be large. The default records the summary alone with an empty event stream.

## Preserved allocation finding

The bounded stock inventory established zero reclaimable bytes. Blade capability strings belong to shared initialization, Moonshot diagnostics belong to a rejection path, and the three SL chassis client spans of 180, 180 and 328 bytes lack proven exclusive entry and ownership. Drive-enclosure diagnostics and alternate or auxiliary fan handling also retain callers or exceptional uses. Trace coverage supplies no ownership evidence. The tested hold policy stays separate from these stock runs.
