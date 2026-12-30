# Six more fan retries and the first EEPROM reply

The fan worker and its parent each repeat the power-manager lookup six times after [the first retry](volume-retry.md). All twelve replies carry 138. The fan blocks on handle 407 each time. The table and lock observations still match the first fan wait. **Cold startup has yet to issue PWM.**

## What ran

The [6,810 events](volume-i2c.ndjson.gz) contain 1,235 resumptions, 310 direct switches and 925 idle deliveries. The first resumption follows Idle. There is no intervening recorded direct switch. For each HEALTH client, four waits hand off to peers and two enter Idle. The requested wait stays at 125 ms. For a peer handoff the checker derives the next deadline from the observed time and remaining interval. Where the worker enters Idle it also checks the actual timer deadline. The fan lookups occur 10–11 modeled microseconds after the corresponding deadlines.

The kernel timer observed in the earlier I²C pair expires during these turns. The modeled clock crosses the deadline at counter 45,291,362. The checker distinguishes that delivery from the subsequent worker dispatch.

1. The worker replies to the original EEPROM client. The copy returns 1,032 bytes, advancing the descriptor by 16 bytes.
2. The queued clock request transfers 1,116 bytes into the same receive object. The worker resolves GpioService on handle 207. Receipt alone does not prove completion.
3. At `0x24d1c` the EEPROM client's transport result is zero. The reply status is 29. At `0x175f0` the caller sees 29 with count eight. The status is an observation under modeled device behavior. It supplies no verified EEPROM contents.
4. The client arms handle 214 for about 5 ms and switches back to the I²C worker. The trace ends at selection, before its next resumption. Semaphore 87 is still owned by the fan at the observation.

## Limits and next dependency

The [Python continuation](volume-i2c.diff) reuses the [existing I²C observers](../../offline/eeprom_queue.py), simulated reads, discarded peripheral writes and modeled idle samples capped at 1 ms. Neither the device response nor the ordering is a measurement from a physical board. The [discovery comparison](volume-discovery.md) follows the next retries and checks the service directory while the messaging task is still polling. The [empty-platform publication](power-registration.md) supplies a comparison only. The populated replay must establish its own registrations before testing PWM.

## Reproduction

The [checker](../../offline/check_volume_i2c.py) compares the original pair with both transfers, checks the two independent callers and rejects 20 mutations. The second command uses the [pinned environment](health-retry-clock.md) and includes all preceding populated checkpoints.

```sh
python3 -B offline/check_volume_i2c.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-i2c
```
