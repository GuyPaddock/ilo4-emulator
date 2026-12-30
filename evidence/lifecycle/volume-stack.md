# Populated startup reaches the STACKVAS wake

The [cold continuation](volume-stack.diff) starts with the exact [wait 23 recording](volume-retries.md). It adds [56,613 events](volume-stack.ndjson.gz). At modeled counter 42,423,293 µs the scheduler has selected STACKVAS at its saved supervisor return. The parent has yet to run again at this boundary. HEALTH is asleep on its 70th internal NetworkService wait.

## Stock execution with the populated model

* The first three HEALTH lookup retries return synchronously. Each of the next 44 spans two dispatches. The second dispatch reads status 138 from the original descriptor and advances the count before arming timer 66. The two translated entry pages match within every pair. Seven waits select Idle and 40 hand control to a runnable peer.
* During HEALTH wait 30, the STACKVAS poll at 0x13cc0 returns one. At 0x13cf0 the caller requests a five-second sleep. Timer 45 belongs to the same task that made the earlier one-second waits. The wake is 133,144 Q32 units, about 31 simulated microseconds, after the deadline. No intervening STACKVAS parent dispatch was observed. This delay belongs to network startup.
* The log worker completes 115 PJFS exchanges including all three log opens. It registers seven queues, then posts separate receives on the service and semaphore. Both client stores change offset 32 from one to two on their registered pages. Alert mail goes first here. The [empty control](health-rom-reply.md) has syslog first.
* During HEALTH wait 37, partition 47's monitor reads two synthetic zero registers and makes six stores without device effects. The ROM client restarts operation 91 with its cursor advanced by 17 and receives status zero before its next directory call. The empty control switched tasks on return. The ROM service receives 20 bytes, prepares a 280-byte reply and reposts. The client reads the first word, three. Both later EEPROM acknowledgement requests retain their paired descriptors.

The [checker](../../offline/check_volume_stack.py) compares all 47 network wake samples and the STACKVAS selection sample with the table from wait 23. The digest, seven offsets and fields 16–21 plus zero agree. The table retains its synthetic envelopes and seventh entry. Prior storage, CQSBKT failure, board inputs and clock delivery remain modeled. These samples give no evidence of a seventh physical fan, an IP address or PWM duty.

## Reproduce

The recording check uses standard Python. The cold command requires the pinned input and Unicorn environment from the [runner instructions](health-retry-clock.md).

```sh
python3 -B offline/check_volume_stack.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-stack
```

The cold check verifies the original digest and each preceding populated recording. Ten negative checks cover the table, timer, poll result, file open, log receive, ROM read, modeled store, buffer exchange and retry descriptor. The next boundary is the [naming comparison](stack-naming.md), previously exercised with empty platform storage.
