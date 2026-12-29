# SNMP log worker and the remaining fan wait

After the [partition 44 exchange](network-client.md), task `0x24642000` enters partition 29. The [recording](snmp-log.ndjson.gz) follows 76 dispatches through 20 further clock deliveries. At the last poll **fan timer 407 has 32.000 simulated ms left** and power manager timer 47 has 130.988 ms left. Neither task runs here. The first PWM command remains unobserved.

## Which worker read the configuration

The initial task `0x240bc000` and messaging task `0x240a6000` share the provider namespace. The messaging task activated `iLOService_Worker_1`. Matching the activation against the initial task alone would reject this worker. The [observer](snmp-log.diff) checks its original launch, priority 127, entry, local type-6 handle 136, child pointer and live stack bounds. It checks reciprocal request links while that work is outstanding.

1. The client sends 268 bytes on handle 115. Receive 68 pairs with the request while its sibling stays queued.
2. Worker 1 opens the configuration file, reads 18 bytes and closes it. The digest matches the [earlier synthetic write](provider-config.md). Only the equality result is retained. The worker joins semaphore 233 behind its sibling.
3. The messaging task replies using the same two records in reverse order. The client then exchanges 16,456 and 1,880 bytes with partition 19. The model supplies a two-byte register read at physical `0xc000000c` from the existing simulated board at ARM PC `0xb3668`. The physical value has not been measured.

## What the log worker waits for

The scheduler selects `log condition` at priority 63. Its two 40-byte iLOEvents sends carry different descriptors. Type 66 transfers an endpoint and type 67 transfers a reference. The [checker](../../offline/check_snmp_log.py) follows the acquired handle 414 and pairs both sends with replies. The intervening LogService exchange carries 280 bytes each way. The receiver is already current when the kernel reads the sender's descriptor.

At the first access to local page `0xe000`, slots 165–167 point to the [published queue](health-log-queue.md) objects 278, 281 and 282. View 168 maps physical page `0x24096000`. Three checked stores change offsets 32, 4 and 56 before the next send. This observation starts from live handles, without reconstructing a lookup descriptor. The later operation 153 on handle 169 waits on the endpoint paired with the transferred reference. Treating it as a timer would select the wrong object type.

## Why the countdown advanced

Partition 40 task `0x25753000` executes between the modeled 1 ms samples. Eighteen samples precede operation 69 on handle 6. The last two precede operation 90 on handle 182. On the last sample a 40-million-instruction execution budget ends at `0x19d93f0` with no supervisor trap. One additional bounded slice reaches the real call without scheduling a second clock delivery. The kernel selects the poller after every call. The clock advances from 556867687024 to 556953586370 Q32 ticks. The fan deadline stays at 557091025323.

The recording ends when the poller waits on handle 55 and selects the partition 40 peer again. An exploratory continuation observed a file open with a 25-byte path at descriptor `0xa8f4`. The kernel switched to the filesystem worker before reading the caller page. The [power wake continuation](power-wake.md) follows the open and checks the subsequent split transfer.

## Reproduction

Run the [stock replay](health-retry-clock.md) with `--through-snmp-log`. The runner applies Python observers to disposable sources. Use [worker trials](worker-trials.md) for development only. These checks need just the archived metadata.

```sh
python3 -B offline/check_network_client.py
python3 -B offline/check_snmp_log.py
python3 -B offline/check_fan_deadline.py
```

## Verification

The clean stock replay matched the 2,511 preceding events and all 1,545 events here. The new checker rejected 15 independently altered traces. A separate cold trial session matched both recordings before forking. Its first unchanged continuation reproduced the subsequent file-open stop in 0.94 seconds. A trial from the earlier checkpoint needed 21.50 seconds just to reach this one. These are local development timings.
