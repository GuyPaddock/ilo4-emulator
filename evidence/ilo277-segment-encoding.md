# What the iLO 4 v2.77 segmented fan command writes

I examined the stock HPE CP046020 firmware offline. Its extracted `ilo4_277.bin` had SHA-1 `128f2ce1834dd68e0b2d806243e14fcc27b51364`, matching the patch project's reference. The addresses below are ELF section addresses in the decompressed application image. They identify the thermal command handler and evaluator. This analysis did not exercise the setter on the server. [HPE package](https://downloads.hpe.com/pub/softlib2/software1/sc-linux-fw-ilo/p192122427/v188589/CP046020.scexe) · [Reference image hash](https://github.com/kendallgoto/ilo4_unlock/blob/d0ff58df6716eba48d21b58b5e047864ff4a7409/patches/277/config)

The command's usage string reads `alg: alg ALG PIECE TYPE LOW HIGH ARG1 ARG2`. The handler at `0xe1a17c` reads seven numeric operands. It sets a per-algorithm byte at offset 0xa8 to 1, then updates one eight-byte record selected by the zero-based piece index. The evaluator visits at most six pieces, in ascending order. The following layout is relative to the beginning of the selected piece.

| Byte offsets | Meaning | Behavior of the setter |
|---|---|---|
| 0 | Piece kind. The diagnostic printer labels 1 as F and 2 as L. | Preserves the existing kind. |
| 1 | Flags. The fixed-output path tests bits 1 and 2. | Replaces this byte with the low eight bits of the operand labeled TYPE. |
| 2–3 | Low temperature, signed little-endian hundredths of a degree Celsius. | Multiplies the parsed LOW integer by 100 before storing it. |
| 4–5 | High temperature, same representation. | Multiplies the parsed HIGH integer by 100 before storing it. |
| 6 | First argument. For a linear piece, the low endpoint in raw PWM counts. | Stores the low eight bits of ARG1. |
| 7 | Second argument. For a linear piece, the high endpoint in raw PWM counts. | Stores the low eight bits of ARG2. |

The argument and byte stores are at `0xe1a1bc–0xe1a29c`. The piece scan at `0xe11b5c–0xe11e00` stops at a zero high bound. Its in-range comparisons include both endpoints, so adjoining stock pieces match at the shared boundary and the evaluator reaches the earlier one first. The linear evaluator reads both endpoints at `0xe11f94–0xe1209c`. The diagnostic printer chooses F or L at `0xe17854–0xe17880` and prints the active linear endpoints at `0xe17a30–0xe17a74`. The observed PCI 3 points of 86 counts at 28 °C and 93 at 29 °C agree with linear interpolation between 30 and 100 counts over 20–30 °C. [Recovered tables](approved-ilo-reset/fan-info-a.txt)

The handler writes several fields in sequence and returns. I found no transaction, previous-record copy, or save-to-flash call in that path. The separate MS diagnostic prints a PWM's associated sensors and algorithm outputs. Its loop at `0xe1a2b8–0xe1a3cc` does not print the flags byte. The community's packed two-byte PID-alias example uses a separate command path. [Published example](https://www.reddit.com/r/homelab/comments/sx3ldo/comment/i4bcpb1/) · [Maintainer on reset behavior](https://github.com/kendallgoto/ilo4_unlock/issues/22#issuecomment-2960923470)

## Rollback consequence

Use integer degrees Celsius and separate PWM endpoints when modeling this command. Keep all operands within the documented-by-observation representation. The recovered table supplies the L kind and the active endpoints but does not give the original flags byte. The local setter also sets the per-algorithm byte unconditionally. I could not verify an exact byte-for-byte inverse for the server or a native persistence mechanism. A guessed value derived from the letter L would overwrite a different field. Until a trustworthy source provides the original flags and algorithm state, leave the stock curve in place. A separately approved iLO reset reloads native policy and loses runtime overrides. It cannot reconstruct a prior customized state.
