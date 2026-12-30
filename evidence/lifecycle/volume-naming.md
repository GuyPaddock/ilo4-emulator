# NetworkService with the populated HEALTH table

The [cold continuation](volume-naming.diff) forks at the [STACKVAS wake](volume-stack.md). The [paired recording](volume-naming.ndjson.gz) retains 2,194 control events and 2,528 exploratory events after the common prefix. The [checker](../../offline/check_volume_naming.py) also checks the preceding table sample at the fork.

## Common startup and divergence

Both branches resume the same parent and read 608 bytes from IODNETCFG through handle 53. Both reach command 29. The [existing naming model](stack-naming.md) has the same scope on this schedule.

* **Control.** The parent asks for iLOService twice and gets 138 both times. HEALTH observes two more absent NetworkService results, reaching wait 72. No publication occurs in this interval.
* **Exploratory.** The emulator routes commands 29 and 1 synchronously to the isolated stock handler. Transport and handler context are modeled. The firmware prepares the name ILO and the simulated store retains matching copies. The constructor requests entry 0x12570, priority 127 and a 16 KiB stack. Operation 54 activates handle 101. VascomMsgSvcNw publishes the queue and NetworkService through the directory. The emulator does not inject the registered handle.

## Evidence on the exploratory branch

The worker has two operation 185 restarts with R3 advancing from 0xa5d4 to 0xa600 and 0xa623. The first retains the worker and the second switches tasks. The observer checks the saved values, handle class and R2. The meaning of the cursor remains open. For the observed operation 91 self-restarts the checker verifies a task-owned object and a positive advance equal to the length field. These are observations about these calls only.

There are 22 successful client lookups, 19 queued sends and 27 deliveries to the worker. The first 26 have replies. At the stop, partition 3 has a delivered request awaiting a reply and partition 31 has a queued send. They have distinct descriptors. Three input buffers carry lengths 24, 32 and 24. The corresponding 8 KiB output capacities do not measure transferred bytes.

At counter 42,530,291 µs the released index matches the earlier sample through all seven offsets and register fields. HEALTH reads result zero on retry 70 and obtains handle 97. It also receives 138 for BB_VCOM_MSG_Q. The operation 152 queue record links to request 25 by sender and descriptor. The 860-byte reply reverses the descriptors and matches the digest of the first client's reply. HEALTH resumes with R0 zero and asks for SNTPService, receiving 138.

This run establishes an internal service exchange under the modeled naming conditions. It does not establish an assigned IP address, physical time, seven physical fans, fan dispatch or PWM. The [populated continuation](volume-sntp.md) follows the queued client through both HEALTH exchanges. The [empty-table SNTP continuation](sntp-start.md) has a different schedule.

## Reproduce

Use standard Python for the archive. The second command requires the [pinned input and environment](health-retry-clock.md) and a host with fork support.

```sh
python3 -B offline/check_volume_naming.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-naming
```
