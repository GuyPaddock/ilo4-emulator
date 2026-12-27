# DVI directory transfers and the blocked InetServer send

The [recording](dvi-services.ndjson.gz) adds 119 scheduler turns and 1,342 events after [fan timer rearm](fan-rearm.md). The 44 idle clock deliveries advance simulated time by 40.004 ms. At the last delivery, timer 407 still has 360,755,778 Q32 units (83.995 ms) left. No further fan dispatch, power-service publication or PWM command occurs here.

## What executes

The [extension](dvi-services.diff) observes the existing manager, kernel and application paths. The previous registration observer assumed the command was always `reglink`. Two requests from DVI task `0x224a0000` show why the verb matters.

| Directory name | Verb | Offered / retained handles | Directory index | Record word | New endpoint |
| --- | --- | --- | ---: | --- | --- |
| IRC_CLIPBOARD_TX | register | 186 / 187 | 221 | `0x82` | `0x2637f680` |
| vcom_dvi_svc | reglink | 207 / 206 | 223 | `0x83` | `0x2637f8c0` |

Both names are absent immediately before their respective requests. The manager receives the original command, including its terminator, and returns zero. The observer checks the descriptor page, cursor advance and cleared local slot. The retained endpoint remains in the same slot and links in both directions to the directory's new endpoint. These two samples identify the observed tags. They do not establish the general meaning of the low bit.

Queue registration is separate. Reference 260 maps source 199 at local `0x47000`, physical `0x22472000`. The first store starts at offset 140. The existing page and register checks run before `vcom_dvi_svc_queue` registers with mutex 200 and ready semaphore 201. The earlier removal attempt for the service name returns 138 before the endpoint is published.

## Scheduling and interfaces

- The DVI parent resolves BLACKBOX handle 169. Nine 4,164-byte deliveries reuse the same request and receive records. The first reply has eight bytes and the next eight have four bytes each. The [checker](../../offline/check_dvi_services.py) requires each reply before reuse.
- DVI's `wait_event` and `poll_health` children submit separate iLOEvents requests, one directly paired and one queued. Both receive value 22. The name `poll_health` here belongs to partition 1.
- The `dvcnet` task uses local InetServer handle 146. Twelve transfers end with the request unpaired. The eleventh uses a separate 28-byte buffer at local `0x60384`. The thirteenth leaves the sender in state 21 with request `0x2249f6c0` still linked to receive record `0x2637f6c0`. No completion is inferred from the switch.
- The scheduler selects `engine` at `0x11f6c`. Its `webconfig` lookup returns 138 and it waits 125 simulated ms on timer 208. The last switch selects partition 26 task `0x24118000` at `0x1780a28`.

The task names, keyboard attachment and clipboard endpoint support a remote-console role for DVI. Local IPC cannot demonstrate a network address, external connection or working console. The replay retains the earlier synthetic board, configuration and clock inputs. The clean comparison establishes repeatability under those inputs.

## Next dependency

In a **separate exploratory continuation**, partition 26 handle 147 referred to the new `vcom_dvi_svc` endpoint. The existing single-page checker observed a 36-byte request from record `0x2412bac0` to `0x2249c400` and a 64-byte return on the reversed pair via DVI handle 198. Verify the actual stores and link this request back to the directory entry before accepting it in the next checkpoint.

Further temporary observations included a partition 19 host exchange, two modeled zero counter words at offsets `0x88` and `0x8c`, and two 22-byte filesystem reads. The observer then stopped at a directory reply spanning two pages (descriptor `0xbf54`, nested field `0xc04c`). These observations are outside the archive's coverage. The next observer must establish the second page's backing before accepting the reply.

## Reproduce

Run the [cold replay](health-retry-clock.md) with `--through-dvi-services`. The [fan deadline check](../../offline/check_fan_deadline.py) covers 22 consecutive recordings. For the archived checks alone, run

```sh
python3 -B offline/check_fan_rearm.py
python3 -B offline/check_dvi_services.py
python3 -B offline/check_fan_deadline.py
```

The DVI checker rejects 13 changes to task selection, copies, endpoint identity, queue ownership and blocked requests.
