# HEALTH cold retry replay

Use Linux, Bash, GNU patch, tar, gzip, coreutils and a Python environment with Unicorn 2.1.4. The verified run used Python 3.13. From the extracted archive root run

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-stackvas
```

Supply stock CP046020 separately. The verifier checks its SHA-256 before running. It reconstructs the exploratory emulator from the bundled source and ordered diffs in a temporary directory. The firmware input stays read-only. The run needs no host network connection or live iLO access.

The verifier compares the 32 HEALTH message exchanges, both device-readings registrations and lookups, and the ordered retry trace. It independently checks the kernel event stream for timer waits, lookup results and the final task switch. The first HEALTH lookup and six retries return 138. The seventh wait is pending when the PJFS worker switches to STACKVAS after posting handle 78.

The second command replays the same startup from scratch and checks the first command’s trace as a prefix. It follows STACKVAS through eight PJFS replies and delivery of a ninth request. The last 72-byte header crosses a page boundary after four bytes. The emulator checks the guest mappings, paired request records, descriptor positions and page contents across task switches. The kernel event stream must show nine completed HEALTH retries, a tenth wait and eleven provider lookups. All ten HEALTH and eleven provider lookups still return 138.

Board inputs, initially zeroed configuration SRAM and clock injection are modeled. At a repeated application dispatch in each round, the emulator supplies the next counter deadline to the native callback. The kernel determines which task runs. The guest exchanges data for `i:/vol0/cfg/ipv6_et0.bin` inside simulated memory. This establishes neither an IP lease nor the contents of HoloShed’s actual configuration. Hardware timing, successful iLOService publication and cold fan-worker creation remain unverified.
