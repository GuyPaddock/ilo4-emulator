# From DVI publication to a posted service receive

The [DVI directory transfers](dvi-services.md) lead into 70 more scheduler turns, seven idle clock deliveries and 338 [recorded events](service-post.ndjson.gz). The [observer changes](service-post.diff) run in the disposable replay tree.

## Native execution under modeled inputs

Partition 26 task `0x24118000` uses handle 147 to reach `vcom_dvi_svc` at directory index 223, tag `0x83`, endpoint `0x2637f8c0`. DVI task `0x224a0000` retains handle 206 and receives on 198. The request moves 36 bytes from record `0x2412bac0` to `0x2249c400`. The reply reverses the pair for 64 bytes.

The observer checks ordered store PCs, offsets, values, final count and the destination page. The request uses eight words at `0x200b2fec` and `0x200b2ff4`, then one at `0x200b3038`. A 12-byte tail would use `0x200b301c`. The count is stored at `0x200a34c0`. The reply takes 16 words. Partition 19 task `0x23844000` then exchanges 268 bytes each way with `0x240a6000` via iLOService handle 119. The 67 stores each way belong to the paired receive. Its sibling remains queued.

The `secmgr_config` lookup returns handle 120 at index 216. Descriptor `0xbf54` and nested field `0xc04c` span separately backed pages at `0x23848000` and `0x23847000`. The observer checks the writable second page against the expected update and cursor `0xc05c`. Two [same-partition exchanges](../../offline/local_exchange.py) with `0x2384a000` on receive handle 116 each transfer 4,620 bytes out and 4,616 back. Checks cover pairing, completion, cursors and expected bytes across five and six pages including descriptors. They do not count individual stores for these transfers.

After removal returns 138, registration of `secmgr_service` returns zero. Handle 122 posts record `0x23854100`. Queue links connect it to retained handle 123 and directory index 224 at `0x2637f940`. The [task monitor](task-monitor.md) subsequently uses this endpoint.

## Model and limits

Reads at `0xe18d0` and `0xe18d4` receive modeled zeros at physical `0xc0000088` and `0xc000008c`. The 17 modeled PJFS calls comprise three open/read/close sequences with 22-byte reads and two open/read/read/close sequences with 2,048 and 24 bytes. For the longer read the descriptor, header and first destination share a page at offsets `0x68c`, `0x7bc` and `0x84c` within local page `0x7000`. The observer checks bounds before continuing the source after two mappings. The recording omits paths and configuration contents.

The clock reaches 555678006853 in Q32 seconds. Fan timer 407 remains 339272351 ticks (78.993 simulated ms) from its deadline. Neither power service publication nor PWM dispatch occurs here.

## Reproduce

Use the [cold replay](health-retry-clock.md) with `--through-service-post`. The [checker](../../offline/check_service_post.py) also validates the archived handoff and rejects 12 altered cases.

```sh
python3 -B offline/check_dvi_services.py
python3 -B offline/check_service_post.py
python3 -B offline/check_fan_deadline.py
```
