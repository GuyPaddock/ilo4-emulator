# Power-state monitor and IODSES wait

The [previous checkpoint](power-wake.md) selected the shutdown child. The [continuation](power-monitor.diff) follows 33 more dispatches and [200 events](power-monitor.ndjson.gz) through the second service worker's filesystem request. The power-state monitor blocks on a device while other tasks run. No fan retry, clock advance, `pwrmgr_api` publication or PWM command appears here.

## Scheduled ARM execution

* Partition 20 task `0x23983000` reads the selector at `0x21230`. It sends an iLOEvents descriptor of type 129 and length 40. At `0x1dd68` it stores `0x400303` to physical `0x80200070`. Operation 79 returns zero on handle 76. A task switch separates this store from the next.
* On resumption, `0x1ddd0` stores the same mask to `0x80200074`. Operation 153 blocks on handle 76. The handle references a type 8 device whose driver at `0x200f3cfc` is named `IODSES`. The native request is linked to the device and the waiting task at priority 127. The selected task is `iLOService_Worker_1`. No interrupt or successful monitor wake is supplied.
* The power parent sends task references to `TM_SVC` for the state monitor and transition child. The provider namespace grows from 415 to 417 records. The first send precedes the device wait. The second follows it.
* The shutdown child uses the same request record with two different service receives. Worker 1 serves the first exchange and worker 2 starts the next. The observer checks both launches by the messaging task, handles 136 and 205, stack bounds, namespace, sender and reciprocal pairing. Requiring the earlier SNMP client on every worker resumption would reject normal record reuse.
* Between those exchanges the GPIO worker reads byte 7, stores 27 there and reads it back. The first request transfers directly. Two later requests queue at priority 190. The shutdown child also reads the shared selector after the monitor's stores. The last recorded event delivers a 72-byte header and 20-byte path from worker 2 to the filesystem worker. The path is omitted.

## Modeled inputs and limits

The [board model](../../offline/power_monitor.py) carries state across dispatches. It starts with the existing zero selector. It treats writes at offset `0x70` as clearing the specified pending bits and remembers the last word at `0x74` as an enable mask. Those interpretations are hypotheses. The device name and guest stores do not establish electrical behavior, interrupt delivery, concurrency or hardware timing. In the zero case the initial clear leaves the selector unchanged. Other partitions that use the fixed selector have no general interrupt model.

The scheduled case starts GPIO byte 7 at zero. Two exploratory forks used zero and 255. Exactly two recorded samples differed, the first read and its completion. Both wrote and returned 27. This comparison covers recorded metadata through the attempted worker 2 transfer only. Neither input was measured. The previous [monitor trial](power-monitor-trial.diff) remains a control that stops at the second store.

## Isolated instruction coverage

The [ARM check](../../offline/check_power_monitor.py) crosses 32 combinations of bits 0, 1, 8, 9 and 22 with four combinations of selector bits 24 and 25. It uses a sentinel handle, stops before supervisor execution and enters the successful wait branch separately. It skips the time query and stops before the state handler.

| Guest action | Observed behavior |
| --- | --- |
| Configure and wait | Operation 79 presents `0xffffffff` and `0xff0000`. Operation 153 presents two zero arguments. |
| Successful wait branch | Store zero to offset `0x74`, then load offset `0x70`. |
| No masked bits | Return to the instruction that prepares the enable store. |
| Masked bits present | Store exactly the masked bits back to offset `0x70`. Pass the entire sampled word to `0x1d59c`. |
| State decoding | Bit 24 clear yields zero. Bit 24 set yields one if bit 25 is clear and minus one otherwise. |

These short executions test the guest's use of the registers. The [device tests](../../offline/test_power_monitor.py) separately check the assumed clearing behavior, event arrival during acknowledgement, rejected out-of-order accesses and GPIO readback.

## Reproduction

Use the [stock runner prerequisites](health-retry-clock.md) and an absolute `REPLAY_PYTHON` path. From the extracted archive run

```sh
python3 -B offline/check_power_wake.py
python3 -B offline/check_monitor_trace.py
"$REPLAY_PYTHON" -B offline/test_power_monitor.py
"$REPLAY_PYTHON" -B offline/test_worker_trials.py
(
    set -eu
    ref=$(mktemp -d)
    trap 'rm -rf -- "$ref"' EXIT
    tar xf reference-source.tar.gz -C "$ref"
    PYTHONPATH="$ref/offline/qualification:$ref/offline/recovery" \
        "$REPLAY_PYTHON" -B offline/check_power_monitor.py /path/to/firmware.bin
)
bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-power-monitor
```

The [trace checker](../../offline/check_monitor_trace.py) validates scheduling, the device wait, task references, transfer ordering and 12 altered traces. Use [worker trials](worker-trials.md) with `--trial-power-monitor` to investigate subsequent dependencies.

## Verification and further exploration

The independent cold run from a clean archive matched all 200 events and passed the earlier checkpoints. A separate trial parent matched the four prefix recordings before accepting input. The [API launch trial](power-api-trial.md) continues after this point. The separate `--through-power-api` run now reproduces that launch from cold startup.
