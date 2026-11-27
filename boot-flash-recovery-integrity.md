# HoloShed recovery decision

For a future incident, see the [DL380 Gen9 recovery decision tree](holoshed-recovery-decision-tree.md). It distinguishes hardware restart, a valid-image startup hang and confirmed kernel recovery.

**Keep the five-second hold in offline emulation.** HPE documents recovery when the kernel detects a corrupt main image. Its Gen9 diagnostics also describe a different outcome in which the kernel launches and subsystem startup stalls. The available documentation gives no guaranteed route from that second state into flash recovery. That is the failure case that matters for a structurally valid image containing faulty application code. [HPE iLO 4 User Guide, recovery, p. 355](https://images-na.ssl-images-amazon.com/images/I/C103wm02ehS.pdf#page=355) · [HPE ProLiant Gen9 Troubleshooting Guide, iLO POST LED indicators](https://support.avaya.com/css/public/documents/101016401)

## What the stock archive establishes

The reference is HPE Smart Component CP046020. Its archived update member matches the local firmware.bin. The package, update and decoded application hashes were checked independently. The inventory hashes all 16,784,156 bytes of the update, including headers, gaps and the footer. All intervals below use file offsets with the end excluded. Board-specific configuration and flash erase geometry cannot be recovered from these offsets. [HPE distribution](https://downloads.hpe.com/pub/softlib2/software1/sc-linux-fw-ilo/p192122427/v188589/CP046020.scexe) · [Component hashes and complete byte map](evidence/ilo277-boot-baseline.json)

| Component | Update-file interval | Evidence |
|---|---|---|
| Package metadata and outer boot header | 0–0x1f5c | Includes the signed wrapper and target metadata. |
| Main application record | 0x1f5c–0xd24cc8 | Decodes to a 24,048,632-byte ELF containing the health task, normal firmware update module and application boot table. The latter is distinct from the boot block. |
| Main kernel record | 0xef1b1c–0xf68b1f | Decodes to 794,624 bytes. |
| Recovery kernel record | 0xf71b1c–0xfe8b1f | Identical to the main record, including its header and packed payload. The two records occupy different locations. |
| Boot block including trailer and footer | 0xff1b1c–0x1001b1c | The footer locates the final 65,536 bytes. HPE documents a physical service condition under which the boot block becomes programmable. |

Both kernel records have the same load-address field and decoded SHA-256. This supports their use as alternative copies. It does not establish which copy starts on this board, physical write isolation, or an independently resettable recovery processor. Normal boot research identifies the bootloader, kernel and application stages. The ELF describes health code, mutable data, stack and heap. Neither file shows the actual board’s active mappings, configuration contents, or access privileges during execution. [HPE boot-block service conditions, p. 69](https://images-na.ssl-images-amazon.com/images/I/C103wm02ehS.pdf#page=69) · [Airbus firmware format and boot-chain research, pp. 8–12](https://airbus-seclab.github.io/ilo/SSTIC2018-Article-subverting_your_server_through_its_bmc_the_hpe_ilo4_case-gazet_perigaud_czarny.pdf#page=8)

## What can be checked offline

The pinned inventory includes the SPI service's executable section (13,896 bytes) and initialized data (764 bytes). I reproduced both hashes by dumping the named ELF sections with LLVM and comparing them with the slices of the application decoded from CP046020. These hashes cover file-backed content. The SPI heap and stack are NOBITS allocations. Their section sizes do not represent additional stored payload bytes. [Component hashes](evidence/ilo277-boot-baseline.json)

**Build constraint from a negative control.** With the pinned ELF as input, a section-dump invocation of `llvm-objcopy` that also emitted a scratch ELF produced correct individual section dumps but changed the whole ELF from 24,048,632 to 24,041,780 bytes. Its section-header table moved 6,852 bytes earlier. The existing whole-file comparison rejected that scratch output. Treat an ELF emitted by a general-purpose object copier as a new artifact requiring full comparison, even when the operation requested no code changes. The input ELF kept its pinned hash.

**Executable space remains unallocated.** In the stock HEALTH executable load segment, memory size exceeds file size by 184 bytes. The initialized HEALTH data section starts immediately after the file-backed text. Scanning that text found a longest all-zero run of 100 bytes and a longest all-0xff run of four. The compiled worker entry points require 1,368 bytes before integration code. Neither the segment tail nor a contiguous run of uniform fill accommodates that build. Uniform fill would also require an ownership and reachability review before use. This rules out claiming a simple padding allocation inside the current boundary; it does not establish that all existing code is reachable. The approved change list remains empty. [Worker build measurement](PROGRESS.md#compiled-worker-state-and-controls)

The checker accepts a reference by its SHA-256. Packed update and installer candidates must match byte for byte. For the decoded ELF, every changed byte must fall inside a reviewer-approved interval of stock health code and match its exact approved replacement digest. The current approval list is empty. Headers, update code, boot data, gaps, and size changes are covered. The checker reads regular files as data and prints the result. It cannot certify an installed image, a signing chain, runtime behavior or a physical restore. [Checker](offline/recovery/firmware_integrity.py) · [Synthetic boundary tests](offline/recovery/test_firmware_integrity.py)

The separate `verify-reference` command checks all three supplied files. It first matches the actual installer digest, reads its regular update member in memory, requires byte equality with the supplied update, decodes the stock application, and compares its pinned SHA-256 to the supplied replay ELF. The simpler `inventory` command receives only an update and includes the package digest as a reference constant. A fresh verification of the archived installer, update and ELF reproduced the complete saved inventory. One-byte changes made independently to each input in memory were rejected. This establishes the lineage of the stock replay materials. The installed unlocked application, vendor acceptance of a changed application and recovery from a valid-image hang each need independent evidence.

From the workspace root or the extracted replay archive, supply local files:

```sh
set -o pipefail
python3 -B offline/recovery/firmware_integrity.py verify-reference /path/to/CP046020.scexe /path/to/firmware.bin /path/to/stock/app.elf | diff -u evidence/ilo277-boot-baseline.json -
python3 -B offline/recovery/firmware_integrity.py inventory /path/to/firmware.bin
python3 -B offline/recovery/firmware_integrity.py compare /path/to/stock/app.elf /path/to/candidate/app.elf
python3 -B offline/recovery/firmware_integrity.py audit-pair /path/to/stock/firmware.bin /path/to/stock/app.elf /path/to/candidate/firmware.bin /path/to/candidate/app.elf
python3 -B -m unittest discover -s offline/recovery -v
```

The paired audit checks the identities of both references, decodes the application from the proposed container, and compares those bytes with the proposed ELF. Its JSON records separate results for packed-byte approval, ELF-byte approval, and agreement between representations. A file-scope pass requires all three. It rejects changes in container length or the application record header before decoding and uses the reference's decoded size as a hard bound. The stock pair passed. Flipping a bit in a scratch copy of the footer left the extracted application identical and failed packed approval. Flipping a bit in the supplied scratch ELF left packed approval intact and failed both ELF approval and the re-extraction check. The current packed policy admits only stock bytes. Device signature validation and physical flash behavior remain separate qualification gates. [Recorded controls](evidence/ilo277-pair-controls.json)

### Placement decision for the compiled worker

I repeated the nine-entry measurement with the same freestanding C, Clang 23.1.6, function sections and a garbage-collecting relocatable link. Text byte counts exclude call sites, runtime state and associated metadata. The Thumb objects were compiled for sizing only.

| Instruction set | `-O2` | `-Os` | `-Oz` |
|---|---:|---:|---:|
| ARM | 1,368 | 1,388 | 1,456 |
| Thumb | 896 | 896 | 940 |

All six linked objects had zero undefined symbols. Even the smallest exceeds the 184-byte memory tail by 712 bytes. That tail has zero file-backed bytes under the stock load descriptor. The next load segment starts at the end of the current executable mapping in memory and at the end of its stored text in the file. The pinned application is statically linked and stripped. `llvm-readelf -rW` reports no relocations. The project contains no target linker map or relocatable HEALTH inputs. Extending the segment across that boundary requires a new layout and evidence that references to displaced content remain valid. An explicit allocation from a target build map, matching relinkable module inputs and a loader contract, or an integrated engineering build with a reviewable map would change this decision. This offline placement gate is independent of signing and physical recovery.

## What still requires evidence

| Question | Decision for HoloShed |
|---|---|
| Which erase blocks are affected? | Offline replay affects zero board blocks. A genuinely isolated RAM experiment would require zero flash program or erase operations attributable to it. For an official normal update, published research identifies application and kernel writes and conditional boot-block programming. For emergency recovery, HPE describes writing a flash partition. Exact physical erase sets for either path remain unverified on this board revision. |
| Can a RAM error persist? | Volatile storage alone gives no containment guarantee. Shared state, requests to privileged update or configuration services, and DMA are potential paths. Their reachability and isolation for a proposed mechanism are unverified. On the stock ELF the health module contains NVRAM diagnostics and the update module occupies separate sections. Separate sections establish file organization only. No supported isolated thermal extension has been identified. |
| Which reset or watchdog restores service? | HPE assigns three different diagnostic outcomes: 0F for kernel recovery after payload corruption, persistent 82 for subsystem startup failure, and E0 for failure to load a kernel. The evidence does not establish an independent watchdog for the bootloader, recovery kernel or update worker that can select a usable fallback after a valid-image hang. A reset can repeat the same failure. |
| What must still work? | Kernel recovery can accept an official signed image when ordinary management services are unavailable. It still needs a functioning boot path, recovery kernel, network path, flash writer and stable power. The extent of its dependence on board-specific network/configuration storage is unresolved. A normal management update also depends on enough of the application starting. |

**Go/no-go.** Before any experiment on the only server, require an equivalent expendable board, an independently verified official signed restore image, and evidence of an HPE-supported restore route with the ordinary management application unavailable in the *valid-image hang* case. On that board record successful cold boot, iLO reset, normal signed update, recovery back to signed firmware, self-test, management access and autonomous fan operation. To claim flash containment, also require independent evidence of erase/program activity and integrity of boot/recovery regions, with expected configuration or log writes accounted for separately. Replacement hardware provides a service fallback but does not demonstrate firmware recovery. Runtime thermal qualification remains a separate gate. [HPE recovery procedure](https://images-na.ssl-images-amazon.com/images/I/C103wm02ehS.pdf#page=355) · [Existing thermal qualification](stock-equivalence.md)
