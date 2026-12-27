# Stock memory regions and the three external references

The [Airbus region parser](https://github.com/airbus-seclab/ilo4_toolbox/blob/master/scripts/iLO4/parse_mr.py) supplied a testable layout for the stock kernel. It describes 2.44.7. Its table address does not apply to 2.77. The [offline checker](../../offline/check_region_catalog.py) uses the existing digest-pinned decoder and reads only the supplied stock reference.

## Static evidence

Starting with the exact names `MR80200` and `MR802F0`, references to their addresses in the loaded 2.77 kernel identify two records at `0x200bed80` and `0x200bedb4`. The name pointer is at offset 32. The low and high words at offsets 8 and 12 match the replay pages. Pointers to those records occur next to each other at `0x200be608` and `0x200be60c` in a 79-entry vector starting at `0x200be5b8`. The next pointer at `0x200be6f4` is zero. The checker follows pointers individually. Consecutive records need not have a constant stride.

| Name | Static bounds | Relevant replay access |
| --- | --- | --- |
| MR80000 | `0x80000000–0x80000fff` | Modeled host halfword at offset `0xbe` |
| MR80200 | `0x80200000–0x80200fff` | Shared board selector at offset `0x70` |
| MR802F0 | `0x802f0000–0x802f0fff` | Board word at offset `0x2c` |
| MRSRAM_ASM | `0xd0000000–0xd0007fff` | Shared synthetic buffer, including the worker's byte at offset `0x27a` |

## Runtime comparison

The replay checks resource lookups against a separate runtime table of 20-byte rows. Compare by name. For example, the zero-based static index for MR80200 is 20, while the runtime check uses 36. Among the 26 resources recognized by the assembled host-monitor replay, 22 have equal bounds. Four differ. The [USB power checkpoint](uhci-power.md) adds a 27th resource and a fifth differing pair. It checks the runtime row, referenced object and the copy destination independently.

| Name | Static bounds | Expected runtime bounds |
| --- | --- | --- |
| MRDOWNLOAD | `0x207bc000–0x221bc000` | `0x607bc000–0x621bc000` |
| MRFYIRAM | `0–0x3fff` | `0x67ff0000–0x67ff3fff` |
| MRDVCBUF | `0–0xffff` | `0x67fc0000–0x67fcffff` |
| MRVIDEORAM (console extension) | `0–0xfff` | `0x67ffb000–0x67ffbfff` |
| MRSHMW | `0–0x7fff` | `0x67fe0000–0x67fe7fff` |
| MREXROM (USB power extension) | `0–0xffff` | `0x67fb0000–0x67fbffff` |
| MRDVCCRC ([fan rearm](fan-rearm.md)) | `0–0x3ffff` | `0x67f00000–0x67f3ffff` |

The DVI lookup extends the comparison to 28 named resources with six differences. [Console startup](console-start.md) adds MRVIDEORAM and MR800EF for 30 names and seven differences. MR800EF spans `0x800ef000–0x800effff` in both tables. Each difference preserves the distance between the two bounds. The checker requires each exact pair. It makes no general relocation assumption. This comparison covers the emulator's named expectations. It does not prove all named lookups executed, establish access permissions, identify peripheral side effects or justify returning zero from a register.

Run the [host monitor replay](host-monitors.md) for the expanded table. A quick check against the 12 names in the unextended checkout uses the following command with the replay Python environment active.

```sh
PYTHONPATH=offline/qualification python3 -B offline/check_region_catalog.py .replay-cache/ilo4_277.bin
```

## Other references

The [HPE Redfish emulator](https://github.com/HewlettPackard/ilo-redfish-emulator#available-bmc-types) serves mock API responses. Its listed fixtures omit the DL380 Gen9. API shapes can help evaluate a reporting client. They cannot supply a Gen9 peripheral value or prove a native task ran.

The [ilo4_unlock diagnostic reference](https://github.com/kendallgoto/ilo4_unlock#use) identifies the fan status, grouping, tachometer, PWM and PID fields to compare with archived diagnostics. Its help text for polling gives a nominal default. A measured worker cadence still requires scheduled timer and dispatch events. No external program, model or patch from these repositories runs in this check.
