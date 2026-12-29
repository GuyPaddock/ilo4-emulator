# How HEALTH builds the PWM channel index

**Isolated stock ARM execution.** HEALTH built a six-channel index from seven modeled type-3 records. The [earlier count test](iml-trial.md#what-another-fan-pass-could-establish) supplied the count and offsets. The [new probe](../../offline/check_fan_index.py) starts with those bytes clear and checks the native stores that publish them. The [original reload](health-reload.md) uses empty storage. A [separate cold run](fan-volume.md) executes the actual lookup and both index builds.

## Native execution

At HEALTH-local `0x645b8` the loader begins with the table and arena bases already set to the same synthetic address. It reads the four modeled APM bytes twice through the existing stock partition 25 handler. The [emulated service boundary](../../offline/fan_platform.py) supplies transport success, command 1 status zero and a command 2 lookup result for the first platform query. The data source is a Python byte string. The origin in the response is a synthetic token.

For a present stream the original client requests fifteen 64-byte reads and a final 48-byte read. Each request must match the service, call site, lengths, command fields and expected position. Stock instructions copy the 1,008 bytes to arena offset `0x2000`, set state 4 and call the index builder at `0x64860`. At `0x6489c` the test stops before further configuration queries.

| Modeled result | Bytes copied | Index at the stop |
| --- | ---: | --- |
| Lookup status 3 | 0 | Empty |
| Second read status 1 | 64 | Empty |
| Last read status 1 | 960 | Empty |
| All reads successful | 1,008 | Six physical and one separate entry |

Both partial copies retain exactly the prefix read before the failure. Neither failure reaches an index store. These outcomes apply to this first lookup with initially blank memory. They do not establish the outcome after fallback, refresh or a concurrent update.

## Record counts and lookups

The builder at `0x9d3d4` clears the index area. With initialization byte `0x1503b8` clear it returns 6. With the byte set and the supplied records, the following instructions run.

| Site | Observed effect |
| --- | --- |
| `0x9cd08` | Counts type-3 records into the halfword at table offset `0x1f50` |
| `0x9cdfc` | Clears this count after calculating group starts |
| `0x9d05c` and `0x9d068` | Increments the group count and writes each arena-relative offset |
| `0x9d608` | Subtracts one from a nonzero count |
| `0x9dfb0` | Resolves each physical entry and returns zero just beyond the physical range |
| `0x9e064` | Returns the following entry for a nonzero physical count, otherwise zero |

Direct runs with 0, 1, 6 and 7 type-3 records produced 0, 0, 5 and 6 physical entries. With six records the separate lookup returned the sixth. Removing the last record's `0x1000` flag in the seven-record case still gave six physical entries. This supports a positional interpretation in these fixtures. The [two captured PWM tables](../approved-ilo-reset/fan-info-p.txt) independently show channels 0–5 and global entry 6.

## What was supplied

The two captures agree on all six 16-byte register primitives for register indices 16–21. The probe checks the capture digest and copies those exact primitives. The type-1 header, record lengths and identifiers, terminator, global record, initialization flag, service responses, stack and peripheral backing are experimental inputs. No complete platform definition was recovered from a server. No storage controller or live service participates.

After a successful load the harness restores its initial registers, retains the same guest memory and separately enters the worker's mode decision. In mode 1 the six cached commands and six byte stores matched synthetic group markers 87–92. In mode 3 they were zero. Those values test routing only. No actual temperatures, physical duties, acoustic benefit or safe thermal settings follow from them.

## Reproduce

In a fresh extraction of the post-publication bundle, use the pinned reference and a Unicorn-enabled Python.

```sh
mkdir source
tar xf reference-source.tar.gz -C source
export PYTHONPATH="$PWD/source/offline/qualification:$PWD/source/offline/recovery:$PWD/source/offline:$PWD/offline"
"$REPLAY_PYTHON" -B offline/check_fan_output_count.py /path/to/firmware.bin
"$REPLAY_PYTHON" -B offline/check_fan_index.py /path/to/firmware.bin
```

The new test covers seven direct index cases and five loader cases. Six of those also check the downstream decision. A continuous run needs an independently justified source for the records and actual scheduling through reload and fan wakeup.
