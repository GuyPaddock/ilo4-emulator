# HEALTH configuration and fan initialization

## Question and scope

Can a platform record make the emulated DL380 Gen9 skip the fan initializer? Track three separate milestones. First HEALTH creates the synchronization objects. Then startup must load the platform data and create a fan task. Finally the scheduled task needs a usable thermal table to command PWM. A semaphore alone cannot demonstrate any installed fan count.

## Replay design

Run the offline stock CP046020 replay through the two device-readings registrations. At the first subsequent HEALTH dispatch, fork sequential Linux processes from the same single-threaded Unicorn state. Each child inherits the real registers, kernel objects and guest pages. Changes stay in its private copy. The parent waits for each child and continues with a separate case. No guest entry points or registers are reset between startup and the fan initializer. The standard RTC runs remain independent controls with no modeled service transport.

* Test every possible byte at offset 35 after the three-byte marker `APM`. Leave PMCI on the original service path and stop on the first native timer wait. Verify the handle stored at HEALTH-local `0xc8a6c` against the task's actual object table and the three operation-93 results. Check the handles dynamically because resource lookups can consume another slot.
* Continue two cases with an isolated PMCI handler and an empty inventory. Compare zeroed register storage with an existing `APM` record and flags zero. Demand native acquisition of all three locks and native delivery to the UEFI task. Stop at UEFI's own unresolved platform byte request.
* In the parent alone, let the isolated platform handler read the existing simulated ASM SRAM. Stop at the next service lookup. Require HEALTH to be blocked on its second UEFI transaction with the paired request descriptors intact and all three locks held.

## Evidence boundary

Stock instructions implement HEALTH initialization, the record and inventory handler bodies, kernel object operations and the HEALTH-to-UEFI exchange. The two isolated handlers use fresh application mappings. The emulator supplies synchronous transport, reply copying and transport status zero only for the specified calls. The real service publication, provider task scheduling, IPC overhead and contention are unverified. An empty inventory is a synthetic control. Status 127 is the handler's observed return in that fixture. It does not establish the presence or absence of fans.

The emulator supplies a 4 KiB register bank with an additive checksum, independent of the ASM bank. The isolated PMCI handler receives a free mutex and simulated task-local identity. The HEALTH clock accesses sample the existing modeled board counter. The UEFI worker sees the same zero selector as the other consumers. For the parent only, the model gives the ASM reader a bank pointer, an inclusive bound and a cached false feature-51 answer. The alternative index 5 and requested index 80 both contain zero. No claim is made about the server's physical record, SRAM layout or feature-51 setting.

## Next qualification steps

Follow the pending UEFI transaction using a read-only simulated data source and stop on any unsupported operation. Verify reply lengths, native lock ownership and release before following the constructor. Keep the true service-publication route as an independent control. Require the scheduled fan child to consume the exact handle created during that boot. Compare the first native PWM dispatch with the independent worker fixture and archived server observations. Keep physical access and firmware changes outside this work.
