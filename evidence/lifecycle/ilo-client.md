# From EEPROM exhaustion to a successful host-task lookup

The same partition 17 task that received 138 for `iLOService` during the [first fan retry](fan-retry.md) now receives a reference to the published endpoint. Its lookup descriptor and saved return chain match the earlier attempt. This is the first successful lookup by that task in the continuous replay. The host task still has to use the reference and initialize `hostService` before we can resolve the power manager's dependency.

## Execution boundaries

All four continuations start from the [scheduled EEPROM return](eeprom-return.md). The longer runs sample earlier stopping points in the executing task. They preserve the prior event streams, including fan ownership checks. The emulator observes the ARM service calls and checks their effects in simulated RAM.

| Checkpoint | Scheduled execution | Evidence and checks |
| --- | --- | --- |
| `--through-eeprom-sync` | The messaging parent creates and activates the sync child. The resource manager registers the client semaphore. | [74 events](eeprom-sync.ndjson.gz) · [extension](eeprom-sync.diff) · [checker](../../offline/check_eeprom_sync.py) |
| `--through-ilo-call` | The new child sends a local event. Its parent enters the service constructor. | [14 events](ilo-call.ndjson.gz) · [extension](ilo-call.diff) · [checker](../../offline/check_ilo_call.py) |
| `--through-ilo-endpoint` | Two service workers start, block and leave the parent able to publish the endpoint. | [172 events](ilo-endpoint.ndjson.gz) · [extension](ilo-endpoint.diff) · [checker](../../offline/check_ilo_endpoint.py) |
| `--through-ilo-client` | The original host task acquires a reference to that same endpoint. | [515 events](ilo-client.ndjson.gz) · [extension](ilo-client.diff) · [checker](../../offline/check_ilo_client.py) |

### What the native scheduler does

1. At constructor `0x17a5c90`, the messaging task passes entry `0x185a0`, priority 127 and a requested stack of 5,888 bytes. Its cache handle is 171 and both error words are `0x8000`. These agree with the exhaustion branch of the [isolated study](eeprom-frames.md), which used a synthetic cache handle. The scheduled child receives handle 223. Operations 24 and 54 show the transition from state four to zero.
2. The parent offers semaphore 226 as `SVCSILO_CLNT_SEM`. The manager returns zero, clears the original slot and moves the body to a distinct record in directory slot 208. The earlier isolated experiment supplied 138 at this step. Later the parent reuses slot 226 for a request on a child task. The harness checks its new type and links.
3. A peer in partition 25 acquires a local `SNMPService` reference. Its 1,284-byte request splits after 660 bytes in the receiver. The scheduler selects the synchronization child. That child runs and sends through `iLOEvents` handle 113. The parent resumes and reaches `0x1880be4` with handler `0x13178`, priority 127 and stack argument 16,384. The constructor hook also checks the three stack arguments 2, 268 and 268.
4. The constructor creates `iLOService_Worker_1` and `iLOService_Worker_2` on handles 136 and 205. Each has a request posted against its task object before activation. The parent maps one private page at local `0xeb000` and registers `iLOService_queue` with region 228, mutex 112 and ready semaphore 294. A local 2,652-byte SNMP reply crosses both source and destination page boundaries. The harness compares all six affected pages and both descriptor cursors. The event worker returns 22 to the sync child.
5. Both workers run at `0x1880c98` and block on semaphore 233. The second wait leaves the first request at the head and links the second request through its list node. The count changes from `0xffffffff` to `0xfffffffe`. The parent receives 138 for removing the old service name, then zero for registration. The harness checks the unique directory entry at slot 210, the freed offer slot and both directions of the endpoint pair.
6. The messaging task posts receives on semaphores 57 and 294 and blocks. The synchronization child completes two 20-byte requests with 280-byte replies to the partition 22 service, then repeats its event send. The client continuation removes the earlier completed request from emulator bookkeeping before permitting that reuse. The endpoint-only checkpoint stops before reuse and does not exercise this cleanup. The checker also pairs 25 callback entries and returns.
7. Task `0x2361e000` in partition 17 obtains handle 118. Its reference at `0x2361b000` targets `0x2637ef00`, the object in directory slot 210. The last recorded event is the completed kernel lookup. The historical trace label “fan retry caller stack” applies to several callers of a shared routine. The task and stack identify this caller as the host task.

## Verification

Each of the four stopping points was reproduced from a clean extraction with the pinned stock reference. The longest run matched all 775 new events, the 27,847-event poll return and the preceding checkpoints. The four new checkers rejected 49 single-field changes. This establishes repeatability under the supplied inputs.

## Limits and next check

The board inputs, configuration SRAM, GPIO tags, peripheral busy samples and simulated clock remain exploratory. All service exchanges here are local to the emulated system. No external SNMP traffic or host OS request is involved. The same fan still owns semaphore 87 at the last sampled boundary. These traces contain no initial PWM dispatch.

A separate exploratory continuation reached the partition 17 send on handle 118 and stopped on a receiver descriptor read at `0x0607a9e4`. The next check must resolve the service's posted receive and verify both records, transfer lengths, page ownership and reply before claiming a successful host transaction. The subsequent `hostService` and `pwrmgr_api` publications remain open.

## Reproduction

Follow the [pinned setup](health-retry-clock.md). For the four archived streams run the following from the project root.

```sh
python3 -B offline/check_eeprom_sync.py
python3 -B offline/check_ilo_call.py
python3 -B offline/check_ilo_endpoint.py
python3 -B offline/check_ilo_client.py
```

For a clean ARM replay through all four checkpoints use the following command. To stop sooner, substitute the corresponding switch from the table.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-ilo-client
```
