# HEALTH returns from the first PECI timeout

The [recording](peci-timeout.ndjson.gz) continues the [paired IODPECI and timer wait](peci-clients.md#platform-name-and-device-wait). With no device completion, the stock kernel delivers the timer callback. HEALTH removes the outstanding device request and returns to priority 127. This establishes a path out of the wait under the simulated inputs. The [next checkpoint](peci-domains.md) follows the second target through CPU activation. Native fan task creation and initial PWM dispatch remain open.

## Native observations

| Stage | Evidence |
| --- | --- |
| Waiting | While the clock is below the deadline, HEALTH remains in state 21 at priority 190. The replay checks both queue roots, the task request pointer and saved PC and SP after each dispatch. The kernel runs other tasks during this interval. |
| Timer delivery | At Q32 time 444872068273, exactly half a simulated second after the wait began, the timer queue is empty. The device queue still contains the original node. The task's two request pointers now refer to request 190. |
| Callback entry | The kernel writes a 76-byte frame below the interrupted SP. The observer checks the stack bounds, translation, original register bytes, saved SP and PC and unchanged bytes elsewhere on the page. HEALTH resumes at 0x17a3f04 with SP 0x156bc8. |
| Cancellation | The device node remains after handle 2 operation 61. After operation 190 its queue is empty. Both calls return status zero. Operation 168 restores PC 0x1780a28 and SP 0x156c14. The restored caller has R0 equal to 100. |
| Return | R0 is 209 at 0x5ac7c and 0x5ad50, then 4 at 0x5ada4. The stock caller explicitly maps wait status 209 to local timeout result 4. |
| Cleanup | At handle 4 operation 33, HEALTH is runnable at priority 127, slot 191 is free, the original request node is back on the task and both queue roots are empty. Partition 6 is selected. |

### Why the result means timeout here

In the pinned application ELF, map partition 8 with the existing partition loader. The call at `0x5ac78` returns to `0x5ac7c`. The code copies R0 to R2, branches away for zero, compares R2 with 209 at `0x5ac84` and branches on equality to `0x5ad50`. At `0x5ad54`, the PC-relative addition selects the string `peci_g8_run_peci_cmd timeout` at `0x5ae80`. The instruction at `0x5ad7c` sets R6 to 4 and the common return at `0x5ada0` copies R6 to R0. The three recorded instruction sites agree with this path. This interpretation is local to this caller and does not require a diagnostic message to reach a console.

The 9,907 events include 660 native switches and 554 idle clock deliveries. The checker follows each explicit switch to the next recorded task and PC. A separate same-task continuation follows CHIF queue registration. Idle records identify the caller that blocked, so the checker does not infer the wake target from that field. The timer callback frame is created during a clock delivery. It is possible for a timer to wake HEALTH before the device request has been cancelled. Treating wakeup as completion would miss this distinction.

## Modeled inputs and limits

- The no-completion branch inherits the earlier board and filesystem assumptions. The emulator supplies no PECI response, completion interrupt or synthetic return status. The existing idle sampling model advances time during simulated peripheral busy periods, capped at the outstanding deadline. There are 499 samples of 1,000 counter units and a final sample of 946. Other idle deliveries also advance the clock. This timing is unrelated to the monitor's five-second retry.
- The GPIO monitor receives 18 zero register words and 128 bytes from the existing simulated board page. The GPIO service receives three zero bytes and its three stores are recorded and discarded. Additional I2C bytes come from the simulated register page and stores remain observational. These values have no physical board qualification.
- Interleaved traffic includes the 22-byte notification, a 1,116-byte RTC transfer and two GPIO requests. The replay checks translated memory, message owners, reciprocal records, cursor movement and copied payloads. It also follows seven queued PMCI messages and 49 queued PECI feeder messages to BLACKBOX. A successful transfer does not establish the physical meaning of its contents.
- The next investigation should follow HEALTH after the priority switch and capture the next register sequence separately. A device-success branch still needs an independently supported response and completion signal. This replay does not establish that the physical machine normally times out.

## Reproduce

Run from the checkout or the extracted post-publication archive. The first command checks the recording against preceding queues and rejects 21 mutations. The second executes the stock code with the [cold replay prerequisites](health-retry-clock.md) and compares all events. The [ordered diff](peci-timeout.diff) changes the disposable emulator only.

```sh
python3 -B offline/check_peci_timeout_trace.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-peci-timeout
```
