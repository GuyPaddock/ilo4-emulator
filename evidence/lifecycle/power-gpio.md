# Power manager receives a GPIO reply

The [25 turns](power-gpio.ndjson.gz) after [hostService and GPIO lookup](power-host.md) contain 605 events. Stock code transfers the reply to the power task. The task has yet to consume it in this checkpoint. No new `pwrmgr_api` lookup or initial PWM dispatch is established.

## Observed execution

* Two workers wait on semaphore 233. Task `0x2408d000` is first, then `0x24088000`. The second wait leaves the signed count at −2. A separate receive on handle 59 consumes the single available count on semaphore 57. Both 268-byte iLOService replies and the 272-byte OEM reply reverse their earlier request records.
* Power task `0x23990000` sends 12 bytes (`e10b00490000000000000000`) to GPIO worker `0x23240000`. Client `0x22610000` queues behind it. An intervening USB task delivers a 24-word startup notice.
* GPIO code at `0x10b1c` stores byte zero at simulated address `0xd1000049` and returns 515 bytes to the power task. It accepts the queued call, stores byte 128 at `0xd100002e` and returns another 515 bytes. The [extension](power-gpio.diff) records and discards both writes. Pin function, electrical effects and hardware response remain unknown.

## Modeled inputs and limits

The [USB model](../../offline/power_gpio.py) checks the task, mapping, instruction, width and offset. It supplies zero for the read at `0x800000de`. The ARM code stores `0x40` there and halfword 138 at both `0x80400010` and `0x80400012`. All three stores are discarded. These observations are conditional on the synthetic read. They do not establish actual USB register state or device readiness.

The [deadline check](../../offline/check_fan_deadline.py) follows timer 407 across 16 traces. At the last idle clock delivery it finds 555,480,219,314 − 555,368,691,897 = 111,527,417 Q32 units remaining, or 25.967 simulated ms. This measures neither physical time nor the delay to a successful service lookup.

## Next dependency

A separate exploratory continuation admits another hostService client (task `0x2260b000`, handle 143) through the same page checks. Command 28 pairs directly. An iLOService receive then pairs with `0x2384a000` while the scheduler selects `0x234b9000`. Operation 54 on handle 155 selects `UHCI Wait Power Events` at priority 190. It stops on a halfword store at PC `0x178d0` to simulated address `0x80400022`. Reproduce these task and request relationships before extending the USB model. These extra turns are outside the archived replay.

## Reproduction

Run the [cold replay](health-retry-clock.md) with `--through-power-gpio` to include both power checkpoints. To check only the archived evidence run

```sh
python3 -B offline/check_power_host.py
python3 -B offline/check_host_replies.py
python3 -B offline/check_power_gpio.py
python3 -B offline/check_fan_deadline.py
```
