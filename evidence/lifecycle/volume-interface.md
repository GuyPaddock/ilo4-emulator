# Populated HEALTH starts the interface children and queues for GPIO

The [channel 16 handoff](volume-chif.md) ends before the parent sends the first child's references. In the [continuation](volume-interface.diff) stock code sends both sets of references, activates the children and runs both on the native scheduler. The parent then blocks on the GPIO service. The new stop is before GPIO processes HEALTH's request.

## Observations under the existing model

* The address-space handler acquires four references per child. Each reply precedes activation at priority 127. The entry PCs, separate stack frames, first calls and waits match the [earlier interface path](health-interface.md). The checker follows the semaphore allocation in this branch's own SMIF trace.
* `eh_intf_servicer` enters at `0x2a480` and waits on semaphore 103. `eh_intf_daemon` enters at `0x2a560` and waits on timer 144 with one Q32 second remaining. These are interface tasks. Neither is the fan task.
* Embedded media reuses its request record. BLACKBOX receives two different 4,164-byte messages, answers with eight and four bytes respectively, and the media task resumes after each. A third send remains pending. The emulator checks each descriptor, mapped client page and copied reply against the saved pages. It does not provide the reply bytes.
* HEALTH obtains handle 143 for `GpioService` and queues a 12-byte read with room for a 515-byte reply. Partition 20 heads the queue. Partitions 49, 8 (HEALTH) and 25 are also waiting. The queue snapshot does not predict execution order.
* The GPIO receive record is already paired with partition 5's `gpio_mon`. The GPIO worker waits separately on timer 47. Its remaining 158,926,674 Q32 ticks correspond to about 37.003 simulated milliseconds. The duration describes this service wait only.
* The parent remains blocked. At counter 43,280,291 µs the platform digest, count, offsets and six captured register assignments plus the zero seventh field still match the handoff sample. No new clock delivery separates those samples.

The synthetic records, isolated naming and modeled SRAM layout remain assumptions. The register read has not occurred at this stop. The first cold PWM output and even the fan task's view of the records remain open. The [populated continuation](volume-peci.md) follows timer 47, rechecks the four queued callers and compares GPIO inputs before reaching IODPECI.

## Reproduction

The [224 observations](volume-interface.ndjson.gz) include the fixed simulated GPIO command, task and page metadata, and digests in place of media log data. The [checker](../../offline/check_volume_interface.py) runs 20 shared child and GPIO mutation tests plus 13 for media, paired ownership and the final platform sample. The second command requires the [pinned offline inputs](health-retry-clock.md).

```sh
python3 -B offline/check_volume_interface.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-interface
```
