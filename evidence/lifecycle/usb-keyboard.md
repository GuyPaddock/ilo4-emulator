# USB listener callback and keyboard queue

**One asynchronous call returns through a callback. The next remains paired when the listener waits.** The [recording](usb-keyboard.ndjson.gz) adds 52 turns and 1,200 events to the [USB listener replay](usb-listener.md). It includes eight more idle clock deliveries. At the last one, fan timer 407 has 90,031,105 Q32 units left, or 20.962 simulated milliseconds. There is still no fan redispatch or initial PWM write.

## Two outcomes on the same handle

The listener resumes at the PC selected by NetworkService. Its handle 303 request uses a separate 28-byte buffer at local address `0x189ef0`. The [extension](usb-keyboard.diff) checks the descriptor, the transfer instruction and the DRAM page before mapping it read-only into the simulated kernel.

The listener then uses operation 60 on handle 308. Both calls start at the same descriptor and use the same asynchronous record. The emulator follows the native return address in each case.

| Observation | First call | Second call |
| --- | --- | --- |
| Cursor after transfer | `0x18a1fc` | `0x18a1dc` |
| Peer | Cleared | Reciprocal link to `0x2637f240` |
| Return | Callback at `0x17a3f04`, then operation 168 restores PC and SP | Directly to the caller with the request still paired |
| Subsequent execution | Listener continues | Listener waits on handle 306 and Idle runs |

This qualifies the distinction between immediate completion and a pending request for these inputs. The observer does not synthesize a callback or force completion. The recording cannot establish whether external traffic would finish the second request.

## Scheduler and queue lifetime

The USB parent activates `USB KB EP0` through handle 317 at priority 203. Two partition 5 clients, `interlock_mon` and `vrd_alert`, later queue on the same iLOEvents endpoint through handle 139. Each enters Idle with a distinct pending record. The observer verifies membership and backlinks through the existing queue walker.

The parent uses reference 257 to map physical region 337 at local page `0xf000`. The existing region observer checks the mapping and first store. The attempt to remove `USB_KB_Mouse_Queue` returns 138 and another task runs. The emulator retains the region identity and the earlier semaphore creation results across this switch. When the USB parent resumes, the registration references the same region, mutex 338 and ready semaphore 339. The reply status is zero.

The parent opens the modeled `usbvms.bin` and requests 72 bytes at `0x1785c8`. The simulated filesystem worker prepares a 72-byte reply. This is a transaction within the replay, independent of the live server's configuration.

## Instruction limits and remaining boundary

At two observed PCs the parent exhausts the ordinary instruction slice before its next supervisor call. The harness permits one bounded continuation of up to eight million instructions per observed pair of slice index and PC. It resumes at the current PC, checks the native supervisor trap and leaves the replay clock unchanged by the allowance itself. This is an execution budget, not a measurement of physical task latency.

The last lookup of `secmgr_service` returns 138. The scheduler selects task `0x23485000` at `0x1d218`. A separate exploratory continuation encountered a first store at local `0x6f01c` after a mapping operation on handle 258. Establish ownership of this view and its source before accepting that store. Its backing and role are outside the recorded checkpoint. The lookup status alone does not identify what blocks the next fan retry.

## Reproduction

Use [the cold replay](health-retry-clock.md) with `--through-usb-keyboard`. The [checker](../../offline/check_usb_keyboard.py) matches the complete sequence and rejects nine mutations. For saved evidence only, run

```sh
python3 -B offline/check_usb_listener.py
python3 -B offline/check_usb_keyboard.py
python3 -B offline/check_fan_deadline.py
```
