# HEALTH cold retry replay

Use Linux, Bash, GNU patch, tar, gzip, coreutils and a Python environment with Unicorn 2.1.4. The verified run used Python 3.13. From the extracted archive root run

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin
```

Supply stock CP046020 separately. The verifier checks its SHA-256 before running. It reconstructs the exploratory emulator from the bundled source and ordered diffs in a temporary directory. The firmware input stays read-only. The run needs no host network connection or live iLO access.

The verifier compares the 32 HEALTH message exchanges, both device-readings registrations and lookups, and the ordered retry trace. It independently checks the kernel event stream for timer waits, lookup results and the final task switch. The first HEALTH lookup and six retries return 138. The seventh wait is pending when the PJFS worker switches to STACKVAS after posting handle 78.

Board inputs and clock injection are modeled. At a repeated application dispatch in each round, the emulator supplies the next counter deadline to the native callback. The kernel determines which task runs. This replay establishes neither hardware timing nor successful iLOService publication or cold fan-worker creation.
