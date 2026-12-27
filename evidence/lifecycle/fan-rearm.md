# Fan timer expiry, service retry and rearm

**The fan task runs again and still cannot resolve `pwrmgr_api`.** The [recording](fan-rearm.ndjson.gz) adds 56 scheduler turns and 1,714 events after [keyboard queue registration](usb-keyboard.md). The scheduler also runs a USB service, host and DVI clients. There is no initial PWM dispatch here.

## Following one timer across tasks

The [checker](../../offline/check_fan_rearm.py) follows fan task `0x229ee000` and timer 407, record `0x229f2840`, from the [earlier wait](eeprom-return.md). All times below are simulated seconds multiplied by 2³².

| Observation | Clock or deadline |
| --- | ---: |
| Last delivery before expiry | 555476113325 |
| Original deadline | 555480219314 |
| First delivery at or after expiry | 555480408292 |
| New deadline | 556017279204 |
| Last delivery in this recording | 555484707554 |

The crossing is 188,978 units (about 44 µs) past the deadline. This measures simulated clock delivery granularity. It cannot establish physical scheduling latency or the normal fan-control period.

The first selection leads to the fan's service lookup. A different HEALTH task, `0x229f4000`, obtains `hostService` handle 412 as its namespace grows from 411 to 412. The fan resumes with status 138 and rearms the same timer for 536,870,912 units (125 ms) before blocking again. There is no intervening clock delivery between the two fan selections. The other HEALTH client's 4,360-byte request and 4,364-byte reply are distinct from the failed power lookup. The last delivery leaves 532,571,650 units (123.999 ms) until the new deadline.

## What enabled the continuation

- The [extension](fan-rearm.diff) follows scheduled USB child 356 from `0x1d218`. At `0x1881164` its constructor takes handler `0x2055c`, request length 460 and reply length 3,084. At `0x18811c4` the queue has four entries of width 512. The [isolated constructor comparisons](../../offline/check_power_service.py) exercise separate instruction spans for USB and the power service (484 and 1,096 bytes). Eight entries need 4,200 bytes, above one page. The halving step yields four. These comparisons skip allocation and cannot establish power-service publication.
- USB reference 258 at `0x234b4300` points to type 4 object 9947 at `0x23235840`. The target backlink and the reference's two list links establish the singleton relationship. The owning namespace at `0x23241000` has only 380 local slots. Treating 9947 as a local handle would misidentify the mapping. Operation 21 maps source 380 at physical `0x23483000` to local `0x6f000`. The replay checks the page table and compares the entire page and register writeback after the 16-byte store at `0x1782b98`, starting at offset 28. Registration of `usb_service_queue` with semaphores 381 and 382 returns zero.
- The two host monitor requests queued at the previous checkpoint enter the pending set at Idle. Their receive and reply events match the original request records in the simulated kernel.
- DVI task `0x224a0000` obtains handles 103–105 for USB's `USB_KB_Mouse_Queue` objects 337–339. Both local addresses (DVI `0xe000`, USB `0xf000`) resolve to physical `0x2348c000`. At `0x1782f44` only the word at offset 80 changes, from one to two. DVI registers `P84_IRC_QUEUE` using 134–136. The scheduler runs `irc_p84`, `irc_tx`, `dvcnet` and `dvcsnd`. The trace includes a [runtime MRDVCCRC lookup](region-catalog.md), a **modeled zero** read at `0xc00000a0` and a successful `IODDVC` lookup. This supports a connection to remote console input. It establishes neither video operation nor a network session.

The next selected task is `dvcnet` at task address `0x22495000`. Continue scheduled service exchanges toward the [power-manager wake](power-delay.md). Keep the synthetic board and clock inputs separate from measured platform behavior.

### Exploratory continuation outside the recording

A disposable continuation admitted DVI handle 169 to the existing BLACKBOX copy and reply checks and allowed a DVI type 67 reference in the event path. It observed nine BLACKBOX delivery/reply pairs, then stopped at a 31-byte `register name=IRC_CLIPBOARD_TX` request from task `0x224a0000` on handle 5, operation 152. The current observer expects `reglink`. Verify the offered object (186), its ownership transfer and directory reply before extending the observer. No registration result was supplied. This continuation is a lead for the next run and is excluded from the replay and timing claims.

## Reproduce

Run the [cold replay](health-retry-clock.md) with `--through-fan-rearm`. For archived checks alone, run these from the project root.

```sh
python3 -B offline/check_usb_keyboard.py
python3 -B offline/check_fan_rearm.py
python3 -B offline/check_fan_deadline.py
```

The checker rejects ten altered service, mapping and transfer fields plus four changes to timer identity, clock, deadline and interval.
