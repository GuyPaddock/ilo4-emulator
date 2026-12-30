# Two iLOService clients on the indexed schedule

After the [last EEPROM attempt](volume-return.md), the messaging task publishes `iLOService`. Two clients that previously received 138 now resolve the same endpoint and exchange messages. The second client sends again. At the stop one of the two receive records is in use and the other is available.

This clears the first missing name in the [service discovery chain](volume-discovery.md). The host parent in partition 17 has yet to obtain its own reference in this window. `hostService` and `pwrmgr_api` remain absent from the final directory sample. The fan owns semaphore 87, with the same table digest, six captured register assignments and synthetic seventh entry. No cold PWM command was observed.

## Execution evidence

The [four reports](volume-service.ndjson.gz) follow one cold run. The [checker](../../offline/check_volume_service.py) requires the previous indexed recording before comparing a new log. The empty-platform execution supplies comparison checks only. Allocation identities differ between schedules.

| Report | Events | Observation |
| --- | ---: | --- |
| EEPROM_SYNC | 74 | `VascomMsgSvcIlo` creates and activates `eeprom SN sync` on handle 250. A peer resolves SNMPService. The client semaphore registration supplies the request tracked at later waits. |
| ILO_CALL | 14 | A peer sends an SNMP request. The new child runs and sends to iLOEvents. The parent resumes and calls the service constructor. |
| ILO_ENDPOINT | 172 | Workers 205 and 235 start and wait on semaphore 128. Queue registration uses source 254, mutex 213 and ready semaphore 294. The broker publishes the endpoint at slot 210. |
| VOLUME_RECEIVES | 807 | The USB client in partition 15 and a client in partition 19 obtain handles 143 and 115. Both original descriptors had returned 138 on each of 24 attempts in the previous poll interval. The power parent still receives 138 for `hostService`. |

Each of the five transfers is 268 bytes. The observer checks 67 payload stores and the resulting destination page for each one. A successful lookup alone would say nothing about this delivery.

## Why both receive records matter

At each native operation 56 switch from the provider, the [observer](../../offline/volume_posts.py) resolves local handles 184 and 185 again. It follows client links in both directions, walks the endpoint’s pending queue independently and checks the selected task. The request retained from registration is distinct from both posted records. Observing a single request field would miss that distinction.

| Wait | Receive 184 | Receive 185 |
| --- | --- | --- |
| Initial posts | Queued | Queued |
| Both clients sent | Partition 15 | Partition 19 |
| Both replies sent and receives posted again | Queued | Queued |
| Partition 19 sends again | Partition 19 | Queued |

The last send reuses the client's original request but reaches the other receive. The wait observer neither chooses a receiver nor supplies a reply. The last send is still outstanding at this boundary.

## Scope and reproduction

The [Python continuation](volume-service.diff) admits scheduled tasks and traces original ARM execution. USB startup interleaves with the client exchanges. A modeled byte and two modeled UHCI halfwords read zero. The emulator records and discards three USB and two UHCI writes. These observations establish no physical device state. The simulated time source, synthetic platform layout, GPIO inputs and I²C device responses remain as in the incoming run. The elapsed time of 24.006 ms is simulated.

The first command checks the archive and 27 deliberately inconsistent variants. The second starts with the [pinned reference environment](health-retry-clock.md), runs [six isolated receive tests](../../offline/check_volume_posts.py) and compares the cold reports. The isolated tests include the opposite one-client pairing and damaged queue links.

```sh
python3 -B offline/check_volume_service.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-service
```
