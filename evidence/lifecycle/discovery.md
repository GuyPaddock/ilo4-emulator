# Discovery queue initialization while embedded media waits

On the [waiting media branch](media-poll.md), 55 more scheduled turns produce 427 [events](discovery.ndjson.gz). The [emulator changes](discovery.diff) follow the original dispatcher and reuse the existing queue, service-copy and clock checks. The new [observer](../../offline/discovery_fill.py) validates the discovery worker’s private page.

## Two clients, one posted receive

Partition 38 task `0x2509d000` and partition 35 task `0x24f5b000` resolve `OEM_service` to the same object through distinct references, handles 70 and 63. The first request pairs with receive record `0x24073100` on task `0x24074000`. The second client blocks with its request still unpaired. The original receive is reused for that request after the first reply. Both exchanges copy 144 bytes out and 272 bytes back. The observer compares the 36 and 68 individual word stores, descriptor counts and complete destination pages.

## Ownership and bounds

The scheduler selects `discovery_svcs_VCom` at `0x12138` on task `0x25093000`. The call at `0x1216c` supplies the name `discovery_svcs`, handler `0x120d8`, request size 4 and response size 196.

- Operation 19 returns handle 82. The source and virtual region records both belong to namespace `0x25048000`. The view at local `0x6000` has no translation before the map.
- Operation 21 binds handle 83 to 82. The observer checks reciprocal links, complete 4096-byte extents and the entire coarse table. The resulting descriptor is `0x25092ff2` at the active virtual page `0x08006000`.
- The constructor receives 256 slots of size 4. Its layout reserves 1036 bytes before a 2076-byte clear. The first store-multiple at `0x1782b98` is checked against the actual registers and writeback. The complete clear has 519 word stores in local `[0x640c, 0x6c28)`. Both views match the predicted page, including the untouched prefix and last 984 bytes.
- The queue registration transfers the region and synchronization handles 82, 84 and 85. The manager replies zero for `discovery_svcs_queue`. Removal of the service name returns 138, then registration of `discovery_svcs` returns zero. This establishes the registration reply. No external discovery was exercised.

The [isolated sizing check](../../offline/check_discovery_fill.py) separately exercises the stock size arithmetic and a synthetic page filled with guard bytes. A 3111-byte capacity yields 130. The 3112-byte and 4096-byte cases reach the allocation call. The isolated test skips allocation and service calls and cannot establish actual ownership.

## Clock and next task

The last of 26 idle deliveries records 555836946413 Q32 ticks, leaving 180332791 ticks (41.987 simulated ms) before fan timer 407. The final two turns exchange 860 bytes each way with local NetworkService. The scheduler selects the partition 35 client for the [ERS continuation](ers-storage.md). There is no evidence of an external connection, `pwrmgr_api` publication or initial PWM output.

## Reproduce

Use [cold replay](health-retry-clock.md) with `--through-discovery`. It includes the isolated ARM check. The [recording checker](../../offline/check_discovery.py) exercises 11 negative controls.

```sh
python3 -B offline/check_media_poll.py
python3 -B offline/check_discovery.py
```
