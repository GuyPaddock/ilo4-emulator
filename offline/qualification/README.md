# ARM and thermal qualification

These harnesses answer different questions. A passing test in one row does not imply the next stage of startup ran.

| Path | What it exercises |
| --- | --- |
| [Kernel startup](check_kernel_network_boot.py) and [dispatch](dispatched_startup.py) | Stock initial tasks, service calls, switches and waits under modeled hardware inputs |
| [HEALTH lifecycle](health_lifecycle.py) and [fan creation](fan_worker_creation.py) | Application startup and separately prepared worker contexts |
| [Workload replay](check_workload_replay.py) | Sampled PCI 3 and PCI 6 temperatures drive the staged model. Recorded fan PWM is withheld for comparison. |
| [Bounded hold](bounded_hold.c) and [output checks](bounded_output.py) | Isolated ARM policy behavior at the output stage, including responses to changing demand |

## Run from the repository root

Use the [offline environment](../README.md). The first command checks the compiled policy. The second prints per-workload comparison data from the archived GPU runs.

```sh
"$REPLAY_PYTHON" -B offline/qualification/arm_policy.py
"$REPLAY_PYTHON" -B offline/qualification/check_workload_replay.py .replay-cache/app.elf
```

For the full suites, see [runner selection](../README.md). For limitations and interpretation, see the [HEALTH coverage report](../../health-lifecycle.md) and [hold qualification report](../../hold-qualification.md).
