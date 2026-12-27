# The last EEPROM request enters the queue

The [previous checkpoint](client-timers.md) left the messaging task waiting on attempt two. In the next [25,874 events](ers-wait.ndjson.gz), that attempt returns status 29. The task sleeps for five simulated milliseconds and submits the final attempt with count one. The fan still owns its original semaphore and makes another 24 unsuccessful `pwrmgr_api` lookups.

## Cross-task checks

The [harness changes](ers-wait.diff) increase the maximum number of dispatches and trace rows. The native clock requests, modeled busy grid and service results are unchanged.

* **Partition 35.** The [earlier wait](health-provider-usb.ndjson.gz) posts record 57 against timer 47 and blocks on handle 62. The same task, `0x24f5b000` in `ers.elf`, is selected during a partition 6 wait. The kernel writes 76 bytes at local `0x1fec34` and dispatches with SP `0x1fec30`. The four bytes below the frame and all other bytes on the page outside the frame remain unchanged. The handler executes operations 61 and 190 on handle 2, then operation 168 restores SP `0x1fec80` and PC `0x1780a28`. Timer 47 is subsequently used for a 125 ms wait.
* **Partition 3.** Timer record 99 runs while send 97 is still linked. The send remains paired when the callback returns. Its link clears by the next observed return from handle 1 operation 0. The client then leaves send 101 pending.
* **Partition 4.** RTC task `0x225a5000` posts record 95 against timer 96 and waits on semaphore 64, which belongs to the peer at `0x225a2000`. Kernel idle becomes current. The next clock delivery resumes partition 6. The continuation checks the same semaphore, node and owner as in the earlier direct switch. It never forces dispatch of the owner.

The [trace checker](../../offline/check_ers_wait.py) connects both timer clients to earlier records and checks the I²C pair, the messaging task's live stack and the fan's ownership on both sides of the retry delay. The peripheral samples and the timing grid remain modeled. At this boundary the last request is pending. Neither exhaustion nor the subsequent service constructor follows from enqueueing it.

## Reproduction

Use the [pinned setup](health-retry-clock.md). The first command checks the archived trace and 11 negative controls. The second includes the stock ARM run.

```sh
python3 -B offline/check_ers_wait.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ers-wait
```
