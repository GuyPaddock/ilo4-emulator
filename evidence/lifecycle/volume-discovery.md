# What the populated fan worker is waiting for

The fan worker is still waiting for `pwrmgr_api`. The earliest identified publisher in the chain is the messaging task `VascomMsgSvcIlo` in partition 25. Its saved ARM frames place it inside EEPROM initialization. The [previous run](volume-i2c.md) stopped after the client received status 29 with eight attempts remaining.

**Both fresh starts reach the requeue with five attempts remaining.** At counts eight, seven and six and at the end of each window, the exact names `iLOService`, `hostService` and `pwrmgr_api` are absent. The fan still owns semaphore 87 and the four-page table digest matches the preceding wait at both final samples. Neither execution observed a fan-output site.

## Evidence for the dependency

The [service checker](../../offline/check_service_chain.py) matches the two upstream callers across the empty and populated schedules. Their task IDs, lookup descriptors and saved return addresses agree. The table below follows the **empty schedule** through later registrations. These are independent observations about the same stock code. No successful registration is imported into the populated run.

| Task | Verified action on the empty schedule |
| --- | --- |
| Messaging client `0x240a6000` | After [poll exhaustion](eeprom-return.md), the caller returns 1. This task starts the sync child, reaches the constructor with return address `0x13744` and [publishes iLOService](ilo-client.md) at slot 210. |
| Host parent `0x2361e000` | The original lookup descriptor now resolves that endpoint on handle 118. The parent creates `hostService_VCom`, whose task `0x23607000` [publishes hostService](host-service.md) at slot 211. |
| Power parent `0x23990000` | The original lookup descriptor [resolves hostService](power-host.md) on handle 93. Later the parent switches to the [power API child](power-api-trial.md) at `0x10070`. |
| Power API child `0x23975000` | The queue registration succeeds before the [exact pwrmgr_api entry](power-registration.md) appears at slot 241. Its local handle is 255. |

The fan and HEALTH parent are separate clients. Their timers are 407 and 66. Both upstream parents use a local timer numbered 47 in their own partitions. The I²C worker uses another timer 47 in partition 9. The [comparison](../../offline/check_volume_discovery.py) follows task, descriptor, saved frames and wait handle together. Counting by name or handle alone merges independent requests.

## Populated comparison

The [Python continuation](volume-discovery.diff) runs two fresh cold starts. Both preserve the same populated fan table. The [observer](../../offline/volume_discovery.py) reads the 1,024 directory records of 100 bytes each at four boundaries. It compares exact NUL-terminated names, so a queue name cannot stand in for a service. Positive controls are GpioService, I2CService and iLOEvents, checked against earlier endpoints. A directory sample cannot exclude a registration that appears and disappears between samples.

The seven-to-six cycle contains 25 retries by the fan, 25 by the HEALTH parent and 24 by each upstream parent. The clocks start these callers at different phases. Four saved task identities and independent timer records prevent double counting.

The control keeps returning zero on the indexed GPIO register. In the second run, after BLACKBOX queues behind the active VRD request, the model supplies the index in the high byte and zero in the low byte. It checks the index against the current ARM register. The activation point makes the input change reproducible. No hardware evidence ties this register to BLACKBOX queueing.

Both runs stop at the first idle delivery at or beyond five simulated seconds after count six is queued. They use the same absolute Q32 deadline. The grid can overshoot by up to one modeled millisecond. This five-second window measures the stock startup path. The fan-hold policy is absent.

The [recording](volume-discovery.ndjson.gz) stores 133 events through the first requeue and 25,322 events through count six once. The two runs agree on those events. From there they agree for another 8,816 events. The first difference is the halfword read at local PC `0x10a78`, offset `0xb8`. The indexed case supplies 256 instead of zero.

| Measure after requeue six | Zero input | Indexed input |
| --- | ---: | ---: |
| Events | 41,988 | 41,845 |
| Task resumptions | 7,588 | 7,508 |
| Direct switches | 2,004 | 1,985 |
| Idle deliveries | 5,584 | 5,523 |
| Time beyond five-second deadline | 584 µs | 523 µs |
| GPIO message copies in either direction | 0 | 25 |
| Unsuccessful power lookups by the fan alone | 40 | 40 |
| Unsuccessful lookups by each of the other three clients | 40 | 40 |

With zero input the GPIO worker repeats 100 clears and 200 reads. With indices it replies to VRD, then handles BLACKBOX and the partition 25 client. The checker follows both queued clients by their original request objects. This resolves a GPIO stall in the model. It makes no observable difference to the service lookup counts over this interval. Later behavior could still depend on GPIO.

## Timing

The checker uses the most recent simulated clock delivery at each message handoff. Queue time runs from the previous blocked client observation until its request transfers to the I²C worker. The second interval ends when the client reads the response. The third ends when the client blocks again. Active instructions between time deliveries carry no independent elapsed time in this model.

| Schedule and poll count | Queue until transfer | Transfer until status | Status until next blocked poll |
| --- | ---: | ---: | ---: |
| Empty reference, six | 995.100 ms | 2,027.243 ms | 5.005 ms |
| Populated, seven | 995.094 ms | 2,027.219 ms | 5.006 ms |
| Populated, six with zero input | 995.112 ms | 2,027.253 ms | 5.002 ms |
| Populated, six with indices | 995.112 ms | 2,027.218 ms | 5.005 ms |

Two one-second requests on the I²C worker's timer 47 lie between transfer and the status read. The approximately five-millisecond sleep on the messaging task's timer accounts for only a small part of the total. Its local handle is 214 on this schedule and 189 on the empty schedule. The immediate retry timer does not measure the time to service the request.

## Limits

The stock tasks, timer operations, IPC and caller stacks execute under the existing simulated board, peripheral and clock models. Status 29 follows synthetic device behavior. No physical EEPROM failure, real-time delay or fan response can be inferred. The harness preserves existing observer paths for later workers from the [empty schedule](worker-delays.md). Inclusion of a handler does not establish its execution.

The next dependency to follow is the messaging task through the five remaining attempts, the caller return and its creation of the synchronization child. Preserve the status supplied by the modeled I²C path. A successful lookup on this schedule needs its own matching publication and endpoint evidence.

## Reproduction

From the project root, the first two commands need only Python and the archived observations. The third uses the [reference image and pinned environment](health-retry-clock.md). It also runs [isolated directory and queue tests](../../offline/check_volume_observer.py).

```sh
python3 -B offline/check_service_chain.py
python3 -B offline/check_volume_discovery.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-discovery
```
