# STACKVAS wakes while HEALTH waits for NetworkService

The [exploratory cold replay](health-retry-clock.md) now follows the [ADR checkpoint](health-adr.md) through HEALTH wait 69. The five-second startup sleep ends. STACKVAS starts `IPv6CfgMaint` and asks for `iLOService` twice. HEALTH is still looking for a different name, `NetworkService`. All of these lookups return 138. The trace shows neither an IP address assignment nor a fan task created by cold startup.

## Which task is waiting for what

| Task | Stock instructions and kernel events | Limit of the observation |
| --- | --- | --- |
| HEALTH | 34 more lookups, each split across two dispatches. Timer 66 advances by 125,000 board counts per wait. | The prefix changes in every pair. The same translated instruction page and saved frame establish code continuity. The instruction page alone cannot identify the reply buffer. |
| STACKVAS parent | Its original timer 45 has about 4.0474 seconds remaining at HEALTH wait 35. The kernel next selects it during HEALTH wait 67. | The resumed time is about 0.500 ms past the deadline on the simulated 1 ms clock grid. This does not measure hardware latency. |
| IPv6CfgMaint | Operation 54 activates handle 88. The kernel selects the child at local `0x132dc` during the parent's first iLOService lookup. The child waits five seconds on timer 90. | Running the task establishes neither link state nor successful interface configuration. |
| STACKVAS parent after activation | Both directory replies lead to 125 ms waits on timer 45. The second wait enters idle. | The retry limit and effect of exhausting it remain open. |

The [trace checker](../../offline/check_rom_trace.py) checks that the same parent and timer survive the sleep, with no intervening parent dispatch. Its deadline and dispatch samples are 439730979536 and 439733127019 in seconds scaled by 2³². Stock execution reaches local `0x13cf4`, returns 1 four times at `0x13d1c`, then 1 at `0x13da0`. At `0x13fc0` the two observed values are 1 and 0. These values alone have no established network meaning.

## A possible dependency before NetworkService publication

After the IPv6 child activation, the cold run records operations 88, 185, 185 and 178, all returning zero, before the parent switches out during its iLOService lookup. The observer does not capture the contents of the 608-byte record discussed below.

In an **isolated ARM test**, the call at `0x126a4` enters the constructor for `VascomMsgSvcNw`, the prospective NetworkService worker. Before requesting its creation the constructor calls `0x108d4`, which calls the reader at `0x100f4`. The test supplies the reader's result and a synthetic record, then executes the caller's original instructions.

* With result zero the caller tests bit 31 in both words at record offsets 16 and 312. When either bit is clear, execution reaches the shared client with destination `iLOService`, a 268-byte request starting with word 29, byte 31 at offset 11 and 268 bytes of reply capacity.
* With both bits set, or with a synthetic reader result of 1, the caller reaches the task creation call site with name `VascomMsgSvcNw`, entry `0x12570` and a 16 KiB stack. The probe stops before creating it.

This provides a concrete explanation to test. The cold trace has not established the return chain, the two words, the meaning of their bits or whether the observed lookup came from this specific caller. The next observer should correlate these with the saved client return PC `0x1eefc` before interpreting the wait.

## Other work scheduled during the waits

**ROM service.** Partition 22's worker selects descriptor `0x55590` with operation 106 on handle 82. The previous receive cursor was `0x555d0`. Partition 47's client cursor remains `0x4bd8` until the reply. The [observer](../../offline/rom_exchange.py) checks the paired requests and permits only the completion count and the 280-byte payload to change on the client's 4 KiB page. It compares the prepared payload with the completed transfer and the buffer when the client first reads it. Operation 66 completes the reply and the worker reposts a receive. The client reads 3 at local `0x4c24` from PC `0x1de04` under the same prefix `0x1a000000`. It reuses its request record for iLOEvents. The word 3 has no verified device interpretation.

**Shared log queues.** The [client observer](../../offline/log_queue_client.py) matches each incoming memory object and two semaphores to the original LogMsgSvcTask registration. Both clients map local `0xc000`. The syslog page maps to simulated physical `0x24098000` and the amail page to `0x24099000`. Initial digests match the registered pages. The conditional ARM store at `0x1782f44` updates the word at byte offset 32 from 1 to 2. At the next supervisor boundary both views must equal the expected full page. The clients then wait on handles 102 and 104 respectively. The meaning of this word and any eventual HEALTH queue use remain unverified.

**EEPROM.** The repeated cache read returns 29. The next 1,116-byte request is labeled `eeprom_ack_poll` with fields `(2, 160, 0, 0)` and line 207. The earlier cache request had `(2, 160, 8, 1)` and line 168. The first poll returns 29 and the count observed at `0x175ec` falls from 10 to 9. The second poll is outstanding. This is stock retry logic under the existing modeled peripheral conditions. No physical EEPROM was read.

## Reproduce and interpret

Run `python3 -B offline/check_rom_trace.py` against the [archived events](health-rom-reply.ndjson.gz). Nine controls change one field each to check that mismatched records fail. For a new cold run, use the [replay instructions](health-retry-clock.md) with `--through-health-rom-reply`. The full run also exercises [isolated tests](../../offline/check_rom_exchange.py) for the client mapping, invalid transfers, conditional stores and poll builder. The isolated cases use synthetic pages. No reply is supplied to the ROM client by these observers in the cold run.

This remains exploratory. Board time, peripheral inputs, selected service transports and empty storage are modeled. The next dependency to test is whether the parent can leave the iLOService lookup loop without a successful reply and what the actual provider is waiting for. Concurrent EEPROM polling alone does not prove that it prevents NetworkService publication. The separately initialized fan regression remains independent of this startup path.
