# Second publication to the shared log queues

The [clear media branch](media-boot.md) leaves timer 57 outstanding. The next [55 scheduled turns](second-log.ndjson.gz) contain 1,653 events. The task making progress here is the logging producer in partition 25. A publication to `lcq_health` does not establish that HEALTH processed the message.

## Following the record

1. The host event client queues on handle 217. The event worker later replies to that request. Two other same-partition callers also receive replies. The [emulator extension](second-log.diff) retires their pending entries only after checking the copied page, the two records and the callers’ runnable state.
2. The partition 25 parent acquires `LogService` handle 329 and sends a 280-byte message before yielding. Its local lookup result is available within the turn. The scheduler records the binding when the turn ends. Caller and receiver share a namespace and address prefix. The observer verifies distinct pages, both descriptor cursors and their contents.
3. The writer submits 32 bytes to the simulated PJFS filesystem. The [queue observer](../../offline/second_log.py) checks the previous contents, intermediate page and final page of each queue. At the first supervisor boundary 138 stores have prepared the second slot at offset 584. The two final stores update offsets 16 and 8 in that order. The 32 bytes at offset 596 match the PJFS submission on all six pages.
4. The [earlier publication](smif-start.md) had two readers. For `lcq_amail` and `lcq_syslog` the new starting hash matches each reader’s previous final hash. For the other four queues it matches the first producer’s final hash. Both readers consume the new record through their own views.
5. A 40-byte same-partition event completes during operation 59. The native kernel clears the paired links and makes the logger runnable. The earlier cross-partition observation rule missed this completion, leaving a stale emulator entry. The observer checks the actual destination page and both cursors before removing the entry. The 280-byte log reply then reverses the original request and receive records.

## GPIO and scheduling

The parent allocates `IP->ROM` on handle 330, activates it at priority 10 and attempts to open `i:/vol0/cfg/ilo.bin`. PJFS returns error field 2. When the parent blocks, the native scheduler selects the child at `0x1f88c`.

The child acquires `GpioService` handle 337. A 12-byte message reaches the GPIO worker. Its read-modify-write at modeled address `0xd1000004` changes the retained byte from `0x80` to `0xa0`. The 515-byte reply uses the reversed descriptor pair. The child then queues behind another caller on `iLOEvents` and the kernel enters idle. The byte model does not establish what physical function bit 5 controls or whether the IP configuration changed.

## Reproduce

Follow the [setup instructions](health-retry-clock.md). The [checker](../../offline/check_second_log.py) uses the earlier shared-page trace and exercises 14 negative controls.

```sh
python3 -B offline/check_second_log.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-second-log
```

Two independent cold starts reproduced all 1,653 events and passed the 14 negative controls. One stopped here and the other continued through configuration readback.

The next [configuration replay](provider-config.md) follows the missing file and another service client.
