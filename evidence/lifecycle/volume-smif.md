# The populated fan table survives three HEALTH wakeups while CHIF starts

The [preceding run](volume-sntp.md) ends when the directory returns 138 for `smif_service`. This [continuation](volume-smif.diff) follows the caller and CHIF through a proposed device store, on both synthetic CHIF inputs. The branch with populated records now reaches the same instruction as the [earlier empty-table replay](smif-start.md). HEALTH is still waiting for SMIF. This checkpoint stops before registration.

## What stock code does under these inputs

HEALTH resumes from operation 152 on handle 5 with status zero. That status describes the directory transaction. At local `0x17a3544` the caller reads **138** from the descriptor plus 20. The comparison at `0x18818bc` and the saved return chain match the earlier EH interface initialization path.

Timer 66 arms four times for 2²⁹ Q32 units each, or 125 modeled ms. The fourth wait remains pending. At 42,905,291, 43,030,291 and 43,155,291 modeled microseconds, HEALTH wakes with the same 16 KiB platform table digest as at the SMIF lookup. Its seven indexed records retain register fields 16–21 followed by zero. The six assignments come from captured descriptors. The extra record is synthetic. These samples cannot establish the count the fan worker will use.

CHIF had previously failed to find SNTPService twice. During the first HEALTH wait, the same task obtains handle 74 and receives 548 bytes for its 8-byte request. Its queued second call completes during the fourth wait with a 148-byte reply to a 148-byte request. Nine clients complete 18 exchanges in this continuation. CHIF resumes, obtains seven named mappings and reads a halfword at physical `0x800f0f12`.

| Synthetic value | Observed path |
| --- | --- |
| 1 | Calls local `0x2d0a4`. The switch records 18 mapped pages. |
| 0 | Skips that call. The switch records 17 mapped pages. |

Both paths check all 4,096 device pages for MR82000 and execute 1,824 word stores to clear 7,296 bytes at shared physical `0x67fe0000`. The range already contained zeros, so matching digests alone would miss the writes. Both stop **before** local `0x1018c` writes `0x27fe0004` to physical `0x80200050`. This is a CHIF operation. It establishes no PWM dispatch or device response.

## Why the schedules differ

In the [empty-table continuation with a modeled WHEA offset](chif-whea.md), HEALTH obtains the SMIF handle after the second expiry at 43,077,042 modeled microseconds. On this branch the third expiry at 43,155,291 still leads to 138. The simulated clock has already passed that earlier wake. Use service registration, binding and task dispatch to compare progress across schedules. Neither clock gives a countdown to fan activation.

The log handles also differ. The [checker](../../offline/check_volume_smif.py) links the two LogService exchanges to endpoint 69 in the [populated registration trace](volume-stack.md). It matches all six queue publications to their original source, view and physical page. Each publication has 139 stores. The mail client yields to syslog. After consuming the entry, syslog issues filesystem commands 8, 8 and 13. The last reply is outstanding.

Partition 33 receives the requested 12 bytes from filesystem command 12 and completes command 9. It maps private memory using slots 99 and 100. The observer checks the first multiple store beginning at local `0x904c` against the backing page. The task registers `beaconService_queue` with mutex 101 and ready handle 102, then registers `beaconService`.

## Model and reproduction

This remains exploratory cold execution. Earlier board inputs, volatile storage and isolated naming still apply. The board reads at `0xc00000a0` return modeled zero in partitions 20 and 48. Partition 41 sees two identical clock pairs. Larger emulator instruction and service budgets allow longer turns without directly advancing modeled time. No external communication occurs.

The [paired recording](volume-smif.ndjson.gz) contains 5,849 and 5,848 observations, including their common prefix. It retains lengths in place of xeplat message bytes. The checker alters the same field in both cases for each of 26 negative controls, including the iLOEvents endpoint transfer and the receiving task’s wait later used in the [notification check](volume-timeout.md). The first command uses tracked evidence. The second requires the [pinned inputs and fork support](health-retry-clock.md).

```sh
python3 -B offline/check_volume_smif.py
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-volume-smif
```

The [populated CHIF continuation](volume-chif.md) follows the zero input through logging, service publication and binding. It compares two record layouts before tracing the first interface handoff.
