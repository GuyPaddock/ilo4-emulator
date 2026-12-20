# GPIO ownership while HEALTH waits

[HEALTH's request](health-interface.md) is pending. A different client has the receive record. The [continuation](gpio-queue.ndjson.gz) checks that distinction twice across 4,067 events including 447 application dispatches. These observations apply to the exploratory stock replay.

## Two kernel snapshots

* The GPIO initial task owns request 53 at `0x2321afc0`. Its counterpart `0x22618300` belongs to partition 5's `gpio_mon`. The records point to each other, with local cursors `0x1c6a0` and `0x48b94` respectively. The client is blocked on that transfer. The server task is waiting on a separate timer, handle 47. The remaining time falls from 29.508 to 29.307 simulated milliseconds.
* The [observer](../../offline/gpio_queue.py) resolves handle 59 in the GPIO namespace and follows the kernel's pending tree. The request from HEALTH remains there with partitions 20, 49 and 25. The kernel adds partition 34's `bb_disable_switch` request via handle 196. Partition 20 remains at the head. Tree traversal order alone cannot predict dispatch order.
* At both stops the observer compares the saved physical pages containing HEALTH's request and reply area. Neither snapshot shows a change. There is no application dispatch of HEALTH, GPIO or the paired VRD client between them. A snapshot cannot rule out a write followed by restoration.

## Intervening execution

The stock handler reposts receives twice. BLACKBOX activates `bb_disable_switch` and `bb_core_data` at priority 127. A partition 33 filesystem read returns 12 bytes. The kernel then delivers four bytes from `bb_core_data` to `rtc_service`, copies 60 bytes back using the same records in reverse and releases the pair. The emulator checks descriptors, cursor movement and payload copies. It supplies neither a time value in the reply nor a successful service status.

The kernel selects `Realtime Clock` while the service blocks. The emulator maps an existing stack frame for the kernel store at `0x200b2fec`, checking namespace, bounds, translation and destination. The worker yields to BLACKBOX at operation 169 and resumes later. This schedule does not establish the full semantics of operation 169. At `0x101a0` the worker tests the existing synthetic bit-24 selector at physical `0x80200070`, held at zero. It queues a separate request to `I2CService`. The replay independently checks the directory entry and endpoint pair. It stops after the next idle clock delivery, before any response to this request.

## Limits and next comparison

This branch preserves the previously modeled inputs and the zero-valued GPIO register. No live controller readings were taken. Native task switches, copies and timer records are observations under that model. The roughly 201 microseconds between snapshots reflect the simulated clock. No inference about real service latency follows.

An [isolated retry test](../../offline/check_health_gpio.py) starts in the stock dispatcher, supplies two mismatches and resumes at the instruction following each delay call. The second attempt replaces the first sample while leaving the old second sample in memory. The third attempt clears the index again at `0x10a9c`, replaces all 128 sample bytes and returns with the original length and buffer guards intact. This test skips the delays. It demonstrates why examining a partially filled buffer cannot prove service completion.

The next experiment should keep the stock scheduler running through timer 47 and compare two reads of the same indexed request from identical machine state. One input stays zero and the other supplies only the expected high-byte indices. Follow the kernel reply and receive reposts before attributing any progress to HEALTH. The fan worker has yet to be reached continuously.

## Reproduce

Use [the existing replay prerequisites](health-retry-clock.md). The first command works from a temporary copy of the Python emulator. The second checks the archive with standard Python and rejects 18 altered traces.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-gpio-queue
python3 -B offline/check_gpio_queue_trace.py
```
