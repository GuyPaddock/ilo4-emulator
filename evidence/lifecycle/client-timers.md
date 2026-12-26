# Client timers and the shared EEPROM queue

The [previous run](dhcp6-client.md) ended with send 85 pending. The [continuation](client-timers.ndjson.gz) follows three timer returns and another 56 fan lookups. The messaging task receives status 29 on attempts five, four and three and requeues attempt two. At that boundary the original fan task still owns semaphore 87 and waits for `pwrmgr_api`. No fan output or semaphore release site was reached.

## Which request completed?

The kernel selects partition 3 from partition 6 during a timer wait. It builds a 76-byte frame on the client stack at local offset `0x4b38`. The [observer](client-timers.diff) resolves each object through the **selected** task's namespace, checks the stack bounds and physical page, compares saved registers and verifies that the rest of the stack page is unchanged. The client returns to `0x1780a28` with SP `0x4b84`.

| Client wait | InetServer send | Timer | Callback record | Observed at the end |
| --- | --- | --- | --- | --- |
| 84 | 85 | 86 | 87 | Callback returned and send link cleared later |
| 88 | 89 | 90 | 91 | Same sequence |
| 92 | 93 | 94 | 95 | Same sequence |
| 96 | 97 | 98 | 99 | Timer posted, send remains outstanding at last observation |

Each time the handler runs, the active request is the timer record. Both links between the earlier send and the InetServer receiver remain intact through operation 168. They have separated by the return of the following handle 1 operation 0. This bounds the change without identifying the exact instruction responsible. Neither a successful local operation nor a callback establishes an external reply or an IP lease.

## Scheduling during the fan wait

The provider's priority-one `IdleTask` is distinct from the kernel idle context. During command 4, PJFS becomes current before the kernel finishes reading the client stack. The replay checks the client's original page, the linked records, both descriptor cursors and the entire receiver page. The client gets a 16-byte reply, exhausts its VFS lookup budget and later queries a different service. The four reads from the simulated board page at offsets `0x62`, `0x50`, `0x88` and `0x8c` all returned zero. The values come from the existing model. No physical samples were acquired.

The two RTC tasks trade roles on semaphore 64. Task `0x225a5000` first waits behind `0x225a2000`. When the latter tries again it queues its own request behind `0x225a5000`. The selected owner releases the semaphore. The recorded owner, count and queue head then all read zero. The former waiter resumes and reenters the I²C queue.

The [checker](../../offline/check_client_timers.py) joins the incomplete fifth poll from the [worker waits](worker-delays.md) and the [local sends](dhcp6-client.md) to the continuation. The three **complete** cycles contain 24, 24 and 25 fan retries. The first 17 retries were already counted in the worker trace. Each timer 407 request is for 125 simulated milliseconds. The counter grid, peripheral busy behavior, GPIO tags and platform data remain exploratory inputs. These intervals do not establish real fan timing.

## Reproduction

Use the [pinned setup](health-retry-clock.md). The first command checks the recording with 16 negative controls. The second executes the stock ARM startup path in the disposable replay tree.

```sh
python3 -B offline/check_client_timers.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-client-timers
```
