# Tesla M40 load and iLO fan response on HoloShed

25 November 2026, local time. The sustained matrix multiply brought the passive M40 to the 75 °C test stop in 4 minutes 24 seconds. Fans 4–6 picked up 17 raw counts, or 6.7 percentage points. The selected Qwen2.5-3B FP16 inference ran for five minutes, peaked at 53 °C and added seven counts, or 2.7 points, on the same fans. Keep the stock curves for both PCI zones.

![M40 board power, thermal readings and native fan duty during each workload](m40-stock-cuda-response.png)

| Measured quantity | Sustained FP32 matrix multiply | M40-LLM Qwen2.5-3B FP16 |
|---|---:|---:|
| Workload window | 264 s, stopped on die temperature | 300 s, ended on timer |
| M40 die, pre-load median → peak | 30 → 75 °C | 29 → 53 °C |
| M40 board power, active median / peak | 176 / 184 W | 110 / 133 W |
| iLO slot-2 GPU, pre-load median → peak observed | 40 → 83 °C | 40 → 62 °C |
| PCI 3 zone range under load | 29–32 °C | 29–30 °C |
| PCI 6 zone range under load | 32–33 °C | 32–33 °C |
| Socket 0 / socket 1 peak under load | 39 / 67 °C | 39 / 66 °C |
| Inlet range | 16 °C | 14–16 °C |
| A4000 utilization | 0–1% | 0% |
| Host CPU busy, whole-machine average | 32.5% | 31.6% |

Pre-load medians use the final 30 seconds before each workload. Active power medians use samples with M40 utilization above 50%. Peak power and temperature include the SGEMM watchdog's stop sample. Temperatures and powers are sampled maxima. During the inference window, the first generation completed, and a second invocation started before the timer expired. The binary reported uploading 6,172,360,704 bytes of weights and enabling all 36 layers on the sm_52 Tesla. The result characterizes that CLI decode workload, including model loads. Other batching, prompts and kernels can produce different power and thermal responses.

## Fan response

The table shows the median immediately before each workload and the observed range during it. One raw PWM count equals approximately 0.392 percentage points.

| Fan | SGEMM before → range | Inference before → range |
|---|---:|---:|
| 1 | 17.2% → 16.1–17.2% | 17.2% → 16.1–21.2% |
| 2 | 34.5% → 32.1–34.5% | 34.5% → 32.1% |
| 3 | 34.5% → 32.1–34.5% | 34.5% → 32.1% |
| 4, 5 and 6, each | 36.5% → 36.5–43.1% | 36.5% → 36.5–39.2% |

Under SGEMM, fans 4–6 first rose above the immediate starting duty at 11 s, exceeded the five-minute idle maximum at 161 s, and reached 110 counts near 251 s. After unload they returned to the earlier idle band and stayed there for at least 30 s beginning about 177–178 s later. Fans 1–3 never exceeded their pre-load medians during SGEMM.

Inference produced a brief fan 1 rise at 30 s. The live winner was unavailable. Prior captures show that CPU demand can win this fan. Fans 2 and 3 stayed at 82 counts during the inference window. Fans 4–6 first rose at about 173 s. The inlet cooled during inference, and the region around PCI 6 remained at the cooler end of its previous range. Those background changes limit direct comparisons across runs.

After inference, fans 4–6 returned to 36.5% and held it for at least 30 s beginning about 173 s after unload. Fan 1 was already below its pre-inference median in the first cooldown sample. Fans 2 and 3 had no positive rise to recover from. Sequential sensor reads and the roughly two-second sampling period set the precision of all reported response times.

The stock PCI 3 curve predicted fan 4's exact raw count in 118 of 132 sustained SGEMM samples and 145 of 150 inference samples. Fan 5 matched in the same counts and fan 6 matched in 119 and 145. This compares the reported PCI 3 temperature and the fan reading in the same sampling cycle. Sensor updates, the controller tick, and the IPMI reads need not coincide.

The inference cooldown ran to its ten-minute cap. The M40 finished at 29 °C, 17.4 W and 0% utilization. Fans 4–6 recovered their exact starting duty. Fans 1–3 settled below their starting medians with PCI 6 at 32 °C. The final IPMI check reported all six fans healthy and fully redundant, and NVIDIA listed no remaining compute process. Linux package throttle counters stayed at zero throughout both runs.

## Implication for native tuning

At 32 °C the recovered PCI 3 curve requests 110 raw counts. That is exactly the peak seen on fans 4–6 during sustained SGEMM. With PCI 6 at 32–33 °C, its own curve requests 82–88 counts and can explain why fan 2 stayed level or slowed. In the 20-second GPU pulse the iLO slot-2 GPU reading rose from 40 to 52 °C while both PCIe zones and all six fan duties held steady. Together these observations support an indirect M40 effect through the slot region once the board has time to heat. They leave the instantaneous winning input uncertain. The reboot closed the patched SSH session, and IPMI supplies no winner ID. The FireWire bridge and the ioMemory card have no individual temperature readout in the iLO measurements used here. [Native algorithms](evidence/approved-ilo-reset/fan-info-a.txt) · [Group weights](evidence/approved-ilo-reset/fan-grp-ocsd.txt)

Keep the stock PCI 3 and PCI 6 curves. At the common PCI 3 idle point of 29 °C, the input is already nine tenths of the way along the 20–30 °C segment. Only one tenth of a change to its cool endpoint reaches the 29 °C demand if the warm endpoint is preserved. Lowering the cool endpoint alone also makes each one-degree step steeper. That is a poor match for the goal of reducing fluctuations. PCI 6 spent this test on its 30–35 °C piece, so changing only its sub-30 °C behavior would miss the measured operating range.

The M40 reached the chosen 75 °C test limit at stock airflow below the board's 250 W rating. That 75 °C value is an experimental stop, not a vendor overtemperature alarm. The current GPU-only tests do not qualify lower airflow or simultaneous sustained CPU and GPU operation. Socket 1 previously reached 75 °C under sustained CPU activity at a 17 °C inlet. The physical fan kit, GPU baffle and riser configuration, and applicable minimum airflow at the card still matter. The M40's memory temperature is unavailable. [Prior CPU measurements](evidence/native-passive-summary.json) · [NVIDIA M40 specifications](https://images.nvidia.com/content/tesla/pdf/78071_Tesla_M40_24GB_Print_Datasheet_LR.PDF)

The offline setter analysis identified a second obstacle. The argument labeled TYPE overwrites a flags byte that the recovered table does not display. A future one-record trial needs those original flags, a complete inverse, and readback in the same working diagnostic session. The setter contains no flash-save operation. A manual one-shot replay after an iLO restart would make sense only after the exact curve and rollback pass thermal validation. No replay or continuous controller was installed. [Offline v2.77 command analysis](evidence/ilo277-segment-encoding.md)

## Measurement method

The workstation retained native automatic fan control throughout. A host NVML session sampled the M40 every second. The supervisor checked both Linux package temperatures, package throttle counters, M40 telemetry, IPMI fan running and redundancy flags, the four relevant BMC temperatures, and the Windows guest's A4000 telemetry at approximately two-second intervals. Each IPMI sensor read has its own monotonic timestamp. The test targeted M40 UUID `GPU-e590a24b-e805-dbcd-2e8b-b991dfe1f852`; the A4000 remained assigned to its running Windows guest. Existing host and guest work continued.

The SGEMM run used CUDA 12.9 cuBLAS, FP32 4096 × 4096 matrices, one synchronization per product, and a hard five-minute cap. A five-minute baseline and a 20-second pulse preceded the sustained run. After unload, sampling continued until the M40 die and all six fans spent a minute within 2 °C and two PWM counts of their respective starting values, or ten minutes elapsed. The fresh one-minute baseline before inference used the same telemetry.

The inference run used the existing M40-LLM release executable (SHA-256 `4e1ebe244cbbb41714ae34eea82e8dd1d09fad3f4f6c918edb3d8b855fe066ce`) with the local Qwen2.5-3B-Instruct-f16 GGUF. It used dense KV, greedy token selection, a fixed seed and a prompt requesting an extended numbered list. Window timings include model loading. The outer supervisor limited the run to five minutes and monitored the same stop conditions. It issued the following generation command with the M40 UUID as the only visible CUDA device.

```sh
m40-llm generate Qwen2.5-3B-Instruct-f16.gguf \
  'List and explain the integers from one to one thousand in order. Continue the numbered list with one entry per line.' \
  --require-sm52 --device-id 0 --kv-compress-mode off \
  --max-context-tokens 3072 --max-tokens 2048 --top-k 1 --seed 1
```

Stop conditions included 75 °C on the M40 die or either CPU package, thermal throttling, fan or redundancy faults, and telemetry loss. The M40 driver exposed software thermal slowdown and aggregate hardware slowdown. Its hardware-thermal-specific flag and memory temperature were unavailable. IPMI converts each raw fan count to approximately 0.392 percentage points. PWM reports commanded duty, not airflow through the M40.

The NDJSON files include `start`, `sample`, `stop`, `abort`, and `end` records as applicable. In a sample, `m40` contains UUID, die °C, board W, utilization %, SM MHz and three slowdown flags. `a4000` contains name, die °C, board W and utilization %. `bmc` stores [°C, elapsed seconds] for each sensor. `fan_pwm_sec` gives [raw PWM, elapsed seconds] in physical fan order. CPU readings use Linux package numbering. An early baseline probe ended before a workload started when the first NVML sample took longer than two seconds to arrive. The recorded SGEMM test waited for that first sample before starting its baseline.

[SGEMM samples and stop event](evidence/m40-stock-cuda-run.ndjson) · [Qwen samples and workload timer](evidence/m40-stock-qwen-fp16.ndjson) · [Earlier diagnostic investigation](holoshed-ilo4-fan-report.md)
