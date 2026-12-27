# Listener peer and local NetworkService

The [listener wait](listener-workers.md) selects a priority-10 peer in partition 40. The [continuation](listener-peer.diff) follows that selection through six scheduled turns and [44 events](listener-peer.ndjson.gz). After the third reply the scheduler selects the peer again. This recording ends before it resumes.

## How the lookup crosses pages

The peer starts at `0x20324` and uses a descriptor at `0xaf9c`. Its 28-byte NetworkService lookup starts at `0xaff8`. The first eight bytes occupy the end of physical page `0x25755000`. The remaining twenty occupy the start of `0x25754000`. The nested output at `0xb094` also resides on that second page.

The emulator checks the page table, contents and executing ResourceManager before exposing that page. It compares both complete pages against the expected reply and checks the final cursor at `0xb0a4`. The kernel extends the namespace from 318 to 319 entries. The new slot at `0x25724240` points at the same endpoint as the listener's handle 223. The peer uses handle 319 in the same turn. A separate lookup for `BB_VCOM_MSG_Q` returns 138 despite successful transport.

## Scheduling evidence

Each 860-byte request uses sender record `0x2575f040` and receiver record `0x2251dd40`. The kernel selects the server before copying the request. It reads the source descriptor first. The receive buffer spans two pages with 316 bytes on the first. The existing transfer observer compares the affected pages, cursor advances and reciprocal request links. The reply reverses the records and clears their links. The server reposts its receive and yields to the peer. The second and third requests use a different source descriptor from the first.

The emulator maps existing backing pages and observes native service results. It supplies no new status or network response. No external network, IP assignment or service dependency on the power manager is established. The earlier modeled board inputs and interrupt schedule still apply. No clock delivery, power-manager selection, fan selection or PWM write occurs during these six turns.

A separate exploratory continuation reached the instruction limit on the next peer turn without a supervisor trap. That observation does not establish a hang or an elapsed interval. The next scheduling question is whether an already pending clock deadline can interrupt this runnable task and let other work progress.

## Reproduction

Use [the cold runner](health-retry-clock.md) with `--through-listener-peer`. Run `python3 -B offline/check_listener_peer.py` for the [archived checks](../../offline/check_listener_peer.py) and eleven negative controls. The saved events exclude message contents and payload hashes.
