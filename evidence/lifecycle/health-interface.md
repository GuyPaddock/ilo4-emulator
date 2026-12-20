# HEALTH interface children and the queued GPIO request

The [SMIF replay](smif-transfer.md) ends before the first handoff. This [287-event continuation](health-interface.ndjson.gz) follows the stock kernel through both handoffs, both activations, both task entries and both first waits. HEALTH's parent then blocks on a request to partition 14. The two tasks here serve the HEALTH interface. Continuous startup has yet to reach the fan constructor.

## What executed

| Child | Task handle | Entry | Stack bounds | First call | First blocking operation |
| --- | --- | --- | --- | --- | --- |
| `eh_intf_servicer` | 111 | `0x2a480` | `0x2000..0x3ec4` | `0xafffc` | Semaphore 103, allocated by operation 85 after the SMIF reply |
| `eh_intf_daemon` | 130 | `0x2a560` | `0x5000..0x6ec4` | `0x17a52f4` | Timer 144, one simulated second remaining |

* The parent sends two seven-row object lists through endpoint 46. The handler receives on request 53, replies with operation 66 and reposts. The first transfer creates references 117–120 to handles 111, 1, 113 and 115. The second creates 136–139 for 130, 1, 132 and 134. Source 1 is already a reference. Each new reference resolves to the same underlying object. The [observer](../../offline/health_interface.py) checks free slots, ownership, targets, reciprocal pairing, cursors and complete pages at the transfers.
* The reply source is the handler's last descriptor row. The kernel copies its third word (the bytes `FREE` in both runs through the handler) into the caller's row. The observer treats the word as opaque. It checks that the only caller-page changes are the expected reply fields and that the handler page remains unchanged through the reply. These checks exclude intervening user-mode stack activity.
* Both children begin in state 4 and become ready at priority 127 after operation 54. The kernel selects the servicer after the second handoff and before the second activation. It selects the daemon after the parent obtains a GPIO service reference. The observer compares the entry page against the stock ELF, checks the two RAM frames per stack, then observes actual instructions, saved stack pointers and first call targets. The frames consume 40 and 104 bytes respectively.
* Another BLACKBOX handoff occurs between the HEALTH activations and the daemon's first instruction. The harness distinguishes that notification from the earlier compression startup case and records the native activation of `bb_chif_daemon`. The phase-specific checks validate this particular schedule.

## Current dependency

HEALTH obtains `GpioService` handle 143, then queues `e10301000000000000000000` with a 515-byte reply capacity. The kernel pending tree already contains requests from partitions 20, 49 and 25. Partition 20 is at its head. Traversal order does not establish future dispatch order. HEALTH's request is still pending at the checkpoint.

The earlier [GPIO polling model](../../health-lifecycle.md) returns zero for every indexed halfword. A development observation at this checkpoint found GPIO's receive 53 still paired with the VRD `gpio_mon` task and its initial task asleep on timer 47. That extra inspection is exploratory. The cold replay logs indexed waits and checks the queue, but does not assert that pairing.

[Isolated stock dispatcher tests](../../offline/check_health_gpio.py) separate the two requests. They call partition 14 at `0x104c4` using staged buffers.

* The earlier request `e10a00000000000080000000` clears halfword offset `0xb8` and expects 128 successive high bytes 0–127. Each low byte lands at reply offset 3 plus its index. A mismatch reaches the delay call with 50,000 in R0. The existing zero model fails at index 1 and yields about 50 ms in the scheduled replay.
* Replaying HEALTH's captured payload in isolation reads one byte at offset `0x40` and places it at reply offset 1. No indexed reads occur for that packet. These synthetic runs establish the guest's handling of inputs, not actual board values or a delivered cold reply.

## Fidelity and next step

This exploratory configuration inherits the prior synthetic WHEA layout, peripheral and clock inputs. The emulator maps existing task pages into Unicorn, observes operation results and maintains the list of eligible tasks. It supplies neither child contexts nor service successes. The one-second timer is a wait request in simulated time. No measured wall-clock latency follows from it.

Keep the all-zero control. For an exploratory comparison, supply successive index tags with low bytes held at zero after the checked queue snapshot. Verify the first VRD response and follow native reposts to see whether the pending HEALTH request can run. Keep its separate byte input explicit. No HoloShed GPIO data has been collected.

## Reproduce

Use the repository or unpacked post-publication archive, Linux, Unicorn 2.1.4 and the separate stock CP046020 reference. Replay differences apply to temporary Python files.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-health-interface
python3 -B offline/check_health_interface_trace.py
```

The first command includes eight [isolated task and object cases](../../offline/check_health_interface.py) and five GPIO cases, including a [repeated retry](gpio-queue.md). The second uses only the archived evidence and standard Python. It compares the two handoffs with the [prior exploratory preview](health-interface-preview.ndjson), checks activation separately from entry and rejects 20 mutations. The preview is supporting evidence from the same emulator, without independent hardware confirmation.
