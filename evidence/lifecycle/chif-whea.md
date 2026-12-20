# CHIF error records and HEALTH's first SMIF binding

## Result

The [previous receive](chif-handler.md) now leads to a successful HEALTH directory lookup in the exploratory cold replay. The kernel returns handle 100 for the endpoint CHIF registered. This proves endpoint acquisition in this run. The checkpoint ends before HEALTH uses the handle. No fan task or PWM command has followed from continuous startup yet.

## Why the first record was unmapped

CHIF obtains handle 307 for `uefi_api`. It sends a 292-byte command 1 and receives 152 bytes with a zero first word. The kernel pairs the request and reply descriptors in reverse order on the return. The observed CHIF address bounds are `0x172000…0x179fff` inclusive. The two fields at ASM SRAM offsets 24 and 28 describe the WHEA error-record area. Evidence includes the stock range diagnostic, the `CPER` signature and the 1 KiB record stride.

The stock instructions at `0x2cb48` and `0x2cb7c` read the two words on the zero-result path. The comparison at `0x2cbbc` uses their **raw** sum plus the base. The later pointer selection substitutes a default offset for zero, without repeating that check. The record count is the explicit size shifted right ten bits, or four for zero size.

| ARM input case | Offset | Size field after selection | Records | Evidence |
| --- | --- | --- | --- | --- |
| Zero fields, feature 15 clear | 0x50000 | 0x1000 | 4 | Cold and isolated |
| Zero fields, feature 15 set | 0x2000 | 0xe000 | 4 | Isolated, staged feature cache |
| Nonzero UEFI result | 0x7000 | 0x1000 | 4 | Isolated, staged result |
| Offset 0x7000, zero size, zero result | 0x7000 | 0x1000 | 4 | Cold and isolated |

The archived cold runs fork after the native SMIF receive. The inherited 32 KiB buffer has a single nonzero byte at offset 106. The control preserves it unchanged. The comparison sets only the offset word to the value used by the alternate firmware branch. This is an explicit model input at the checkpoint. We have no archived HoloShed header confirming that layout. A literal pair of 0x7000 and 0x1000 would exceed the inclusive endpoint in the raw comparison. The isolated tests check that boundary too.

* The control's first record load at `0x2ce74` addresses `0x1c2000`. The native page descriptor is zero. The run ends at the actual unmapped read.
* The comparison follows the kernel mappings for the header and final page into the existing simulated shared buffer. The header mapping is read-only. Guest ARM writes four signatures, lengths and flags. The checker reconstructs the entire buffer at `0x2cf54` and checks four subsequent length stores. The two board samples reuse the earlier zero RTC selector. No physical clock or actual WHEA data source is present.

## Evidence on the path to HEALTH

1. A CHIF send is interrupted before its copy. While another task enters the kernel, the paired BLACKBOX transfer completes across five pages. The first aligned source load includes three preceding bytes. The receiver gets the exact 4,164-byte payload and returns eight bytes.
2. The scheduler selects `reset_monitor` at priority 190. Its second event send is queued with the priority in the link field. The replay follows the request tree, matching receive, reference transfer and reply. The next platform task receives a separate reply with words 64 and 22. Their interpretation remains open.
3. The native `platdef_init_task` runs at `0x78ac4`. Operation 7 on handle 14 yields `0x127000`. When `chif_platdef_update` reads `0x136fff` at `0x78990`, both published pointers agree with the ELF mapping. The [metadata resolver](../../offline/qualification/bounded_worker.py) identifies segment 140, `platdef_health`, also at HEALTH-local `0x18f000`. All 48 CHIF descriptors are present. Their physical addresses skip one page after entry 24. The first three match the pages observed during HEALTH reload. The other 45 have no independent HEALTH-side check here. This does not establish a populated thermal table.
4. HEALTH timer 66 reaches its saved second deadline. Partition 7 gets handle 97 before HEALTH gets handle 100. Both reference the registered endpoint. HEALTH's request descriptor and name fit on one page, while the returned reference at `0x15605c` is on the next. The observer compares both full pages, checks the object slot and verifies the final cursor at `0x15606c`. The model supplies no lookup result.

## Reproduce

Use the repository or unpacked post-publication archive with Linux and Unicorn 2.1.4. Supply the stock CP046020 reference separately. The embedded source archive and replay differences affect temporary emulator Python files only.

```sh
REPLAY_PYTHON=/path/to/python bash offline/verify-health-retry-clock.sh /path/to/firmware.bin --through-chif-whea
python3 -B offline/check_whea_trace.py
```

The second command requires only the archive and standard Python. The [trace checker](../../offline/check_whea_trace.py) compares the [168-event control and 2,077-event continuation](chif-whea.ndjson.gz) and rejects 17 individual mutations. The [six isolated cases](../../offline/check_chif_whea.py) exercise only selected ARM blocks. They stage a feature cache and service result and separately enter the record loop. The cold run executes the intervening calls under the earlier exploratory service and board assumptions. Simulated time has no measured wall-clock interpretation.
