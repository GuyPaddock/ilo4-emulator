# Reading the evidence

Start with the question you want to answer. The measurements, simulated results and file inventories have different sources.

| Question | Files | How to read them |
| --- | --- | --- |
| When did the fans change speed? | [Passive PWM samples](passive-fan-pwm-1s.csv) | Each fan has its own elapsed time and PWM count. The six readings in a row were collected sequentially. |
| How did the M40 workloads compare? | [CUDA run](m40-stock-cuda-run.ndjson) and [Qwen inference](m40-stock-qwen-fp16.ndjson) | Use the [workload report](../m40-stock-cuda-report.md) for conditions and limits. These are recorded observations. |
| Which diagnostic tables feed the replay? | [Algorithm table](approved-ilo-reset/fan-info-a.txt) and [PWM table](approved-ilo-reset/fan-info-p.txt) | These historical captures supply inputs to the curve and output checks. See [segment encoding](ilo277-segment-encoding.md). |
| What did the simulated output path do? | [ARM worker dispatch](arm-worker-dispatch.txt), [fault reactions](arm-fault-reactions.txt) and [bounded output](arm-bounded-output.txt) | Read alongside [qualification](../offline/qualification/README.md) and the [policy status](../PROGRESS.md). |
| How far did startup run? | [Lifecycle evidence](lifecycle/README.md) | Follow a checkpoint from its report to the recorded trace and replay code. |
| Which stock files are expected? | [Boot baseline](ilo277-boot-baseline.json) and [paired controls](ilo277-pair-controls.json) | See [offline integrity checks](../offline/recovery/README.md). |

## Check the shared fixtures

From the root run `sha256sum -c evidence/lifecycle/inputs.sha256`. This checks the two diagnostic tables and the passive lifecycle fixture. The separate [source manifest](lifecycle/source-captures.sha256) also names private inputs that a clean checkout may lack.

Only selected captures belong in Git. Local inventories and management transcripts can contain identifying data. Review the tracked files with `git ls-files evidence` before sharing evidence.
