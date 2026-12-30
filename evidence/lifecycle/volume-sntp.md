# Populated HEALTH reaches the SMIF lookup

The [replay extension](volume-sntp.diff) follows the [paired naming checkpoint](volume-naming.md). Only the branch using the two isolated naming calls obtains NetworkService. The control must still reach wait 72 without publication. The [continuation](volume-sntp.ndjson.gz) records the new events separately from the unchanged naming reports.

## Native execution under modeled startup conditions

The first outstanding network reply belongs to partition 3. Partition 31 is still queued at the preceding boundary. The [checker](../../offline/check_volume_sntp.py) matches that queue record to the subsequent delivery, both returned descriptors and the original blocked task’s first resume. It checks the filesystem calls and follows the constructor through the handle 68 activation and execution of VascomSNTP at local 0x115c0.

A client can look up a service and send to it before the scheduler changes tasks. This happens for partition 23 using SNTPService handle 112 and the new partition 31 worker using NetworkService handle 95. The emulator records each binding at the completed directory call, verifies its use in the same dispatch and checks its identity again when collecting the turn. No additional context switch is required.

HEALTH initially receives 138 twice for SNTPService. Timer 66 uses 2²⁹ Q32 units per wait, 125 ms on the modeled clock. The [empty-table run](sntp-start.md) takes three waits. Both use the same service code. The number of waits depends on the relative scheduling of startup work.

HEALTH receives handle 98 and makes two calls. It sends 8 bytes and receives 548, then sends 148 and receives 148. Each reply reverses the request descriptors, and HEALTH resumes after each call with R0 zero. HEALTH next looks up `smif_service`. The directory returns 138 synchronously. The replay stops before the caller reads that result. No SMIF service reply or fan activation is inferred from it.

## What the samples establish

The [2,745-event suffix](volume-sntp.ndjson.gz) contains two timer wakes at 42,655,291 and 42,780,291 modeled microseconds. The last sample follows the SMIF directory return at the second counter value. The digest of all 16 KiB agrees with the earlier NetworkService wake at each sample. The seven indexed records retain register fields 16–21 followed by zero. These observations do not establish continuous immutability between samples, the eventual output count or a seventh physical fan.

Partitions 23, 40, 44 and 8 each complete two SNTP requests. All eight replies have arrived at this boundary. Partition 11, the CHIF candidate, has only two failed lookups for SNTPService so far. In the empty schedule it had already queued a second call. Follow its actual lookup and send sequence here before assuming it can publish SMIF.

The [populated SMIF continuation](volume-smif.md) follows CHIF through both replies and HEALTH through three more timer wakeups.

## Scope

The stock ARM code runs with the earlier synthetic board inputs, modeled storage and isolated naming transport. The emulator permits longer instruction slices for partitions 19, 40 and 44 without advancing simulated time merely because a slice is longer. The two observed board reads return modeled zero at 0xc00000a0 for partition 29 and 0xd1000000 for partition 19. The archived xeplat message retains its length only. The directory names refer to local services. These messages establish neither time synchronization with a network server nor a physical fan response.

## Reproduce

The first command checks archived observations with standard Python. The second requires the [pinned firmware and Unicorn environment](health-retry-clock.md) on a host with fork support.

```sh
python3 -B offline/check_volume_sntp.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-sntp
```
