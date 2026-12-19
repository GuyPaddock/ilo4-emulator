# Three log opens and HEALTH wait 30

After [the STACKVAS poll](health-stack-poll.md), the [next 2,510 events](health-log-open.ndjson.gz) cover three more HEALTH wakeups. The scheduler is still inside the five-second STACKVAS wait. It has not yet reached the anticipated provider constructor or the fan worker.

## What the application actually sees

| Log under `i:/vol0/logs/` | Stock initializer | First PJFS reply word for command 8 | Application descriptor | First seek offset |
| --- | --- | --- | --- | --- |
| `iml.log` | `0x16150` | 3 | 5 | 16383 |
| `gel.log` | `0x16230` | 4 | 6 | 16383 |
| `ers.log` | `0x16314` | 0 | 7 | 4095 |

The kernel transport status is zero in all three cases. Each initializer passes flags `0x202` and mode `0x1ff`, records the returned descriptor and takes the nonnegative branch. The table reports distinct observations at the service and application boundaries. All three initial seeks report error field 22 and the subsequent 18-byte reads report zero bytes. The resulting traffic reflects the simulated filesystem. No real logs were opened or changed.

The ARM tests cover synthetic return values 0, 7, the largest signed positive integer, the sign bit alone and all ones for each initializer. The cold execution observes the actual service calls. The [trace checker](../../offline/check_stack_poll.py) joins submissions, immediate or queued deliveries, prepared replies and client completions. Across both traces there are 110 requests from the log task and 109 completed replies. The outstanding request is still pending at the final checkpoint.

## Additional boundaries

* The middle log causes sixteen 2,048-byte reads. The PJFS worker's source starts at local `0x45ae0` and spans two pages. The first page supplies 1,312 bytes and the second 736. The checker translates both source pages independently and compares the destination pages, including bytes outside the copy. It also checks the extra read at kernel PC `0x200b2fe8`.
* Partition 24 exceeds the previous 256-service harness budget. The trace includes 512 operation-88 returns for handle 197, with 64 and 32 more on handles 131 and 199. Its budget is now 1,024 in this startup phase. The kernel selects the next task. The observer checks the 20-byte request and 280-byte reply on `romchf_service` through the same paired records.
* HEALTH's lookup result remains 138. The prefix changes between dispatches during the lookups preceding waits 28, 29 and 30. The respective prefix pairs are `0x0c000000 → 0x06000000`, `0x10000000 → 0x0c000000` and `0x1a000000 → 0x08000000`. The observer checks the actual read at the current prefix plus local `0x156178`, 20 bytes into the saved descriptor. The recorded physical entry page identifies code. These rows alone do not identify a physical response page.

Use [the cold verifier](health-retry-clock.md) with `--through-health-log-open`. The [diff](health-log-open.diff) changes temporary Python only. For the archived check run `python3 -B offline/check_stack_poll.py --through-log-open`. Earlier simulated hardware and timing limitations still apply.

## Next boundary, exploratory only

A separate continuation observed stock PC `0x1782b98` attempt a four-byte store at local `0xf01c`. Handle 257 referenced a view at `0xf000–0xffff` with a translated page ending in flags `0xff2`. The observer provisionally allowed this one DRAM mapping. The task then submitted a registration for `lcq_health`. Its first three 16-byte descriptors were a 44-byte message and two type-3 references using handles 237 and 238. The generic observer expected a single endpoint. It stopped before completing the call.

The remaining descriptors, object types, ownership, first store and registration result require verification. An earlier [queue registration](health-peer-queue.md) offers a comparison for the descriptor layout. The name alone cannot establish that this queue gates fan creation. Neither the provisional mapping nor a registration result is included in the packaged replay.
