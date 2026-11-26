"""Execute the freestanding C fan policy with synthetic events in an isolated ARM machine."""

import itertools
import struct
import subprocess
import tempfile
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP,
)


def build_program(directory: Path) -> bytes:
    """Compile a self-contained ARM test entry with no runtime or controller symbols.

    Args:
        directory: Temporary destination for compiler and section output.

    Returns:
        Executable instructions for the synthetic test machine.
    """
    source = Path(__file__).with_name("arm_policy_runner.c")
    obj = directory / "events.o"
    raw = directory / "events.text"
    subprocess.run(["clang", "--target=arm-none-eabi", "-mcpu=arm1176jzf-s", "-marm",
                    "-ffreestanding", "-fno-jump-tables", "-std=c11", "-O2",
                    "-mllvm", "-max-store-memset=32", "-Wall", "-Wextra", "-Werror",
                    "-c", str(source), "-o", str(obj)], check=True)
    symbols = subprocess.check_output(["llvm-nm", "-P", str(obj)], text=True)
    sections = subprocess.check_output(["llvm-readelf", "-r", str(obj)], text=True)
    if (symbols.split()[:3] != ["run_events", "T", "0"]
            or "'.rel.text'" in sections or "'.rela.text'" in sections):
        raise ValueError("expected a relocation-free entry at the start of .text")
    subprocess.run(["llvm-objcopy", "--dump-section", f".text={raw}", str(obj)], check=True)
    program = raw.read_bytes()
    if not 0 < len(program) <= 4092:
        raise ValueError("test entry does not fit in its emulated code page")
    return program


def run_events(program: bytes, events: list[tuple[str, int, int, int]]) -> list[int]:
    """Collect one observable result per input event.

    Args:
        program: Test instructions built from the standalone C policy.
        events: Operation, physical fan, 32-bit millisecond tick and native duty.

    Returns:
        PWM bytes or adapter status codes from the ARM execution.
    """
    machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    entry, stack, inputs, outputs = 0x10000, 0x20000, 0x100000, 0x200000
    encoded = b"".join(struct.pack("<4I", ord(op), fan, tick, pwm)
                       for op, fan, tick, pwm in events)
    output_size = 4 * len(events)
    machine.mem_map(entry, 4096, UC_PROT_READ | UC_PROT_EXEC)
    machine.mem_write(entry, program)
    machine.mem_map(stack, 4096, UC_PROT_READ | UC_PROT_WRITE)
    machine.mem_map(inputs, (len(encoded) + 4095) & ~4095, UC_PROT_READ)
    machine.mem_write(inputs, encoded)
    machine.mem_map(outputs, (output_size + 4095) & ~4095, UC_PROT_READ | UC_PROT_WRITE)
    machine.mem_write(outputs, b"\xff" * output_size)
    machine.reg_write(UC_ARM_REG_R0, inputs)
    machine.reg_write(UC_ARM_REG_R1, outputs)
    machine.reg_write(UC_ARM_REG_R2, len(events))
    machine.reg_write(UC_ARM_REG_SP, stack + 4096)
    end = entry + 4092
    machine.reg_write(UC_ARM_REG_LR, end)
    machine.emu_start(entry, end, count=256 * len(events) + 256)
    if machine.reg_read(UC_ARM_REG_PC) != end:
        raise RuntimeError("ARM test adapter exceeded the instruction budget")
    return list(struct.unpack(f"<{len(events)}I", machine.mem_read(outputs, output_size)))


def main() -> None:
    """Check timed transitions and exhaustive five-pass traces on the compiled ARM policy."""
    # A clock wrap, expiry, failed issue, skip, forced zero, untouched front fan,
    # an unknown setting, and disable during a pending hold each have explicit results.
    cases = [
        ("C", 0, 5000, 0, 257), ("N", 4, 0xffffffe0, 93, 93),
        ("N", 4, 0xfffffff0, 86, 93), ("N", 5, 0xfffffff0, 97, 97),
        ("N", 4, 4983, 86, 93), ("N", 4, 4984, 86, 86),
        ("N", 4, 4985, 84, 86), ("E", 4, 4986, 0, 0),
        ("N", 4, 4987, 80, 80), ("F", 4, 4988, 79, 80),
        ("N", 4, 4989, 76, 76), ("S", 5, 4989, 0, 259),
        ("N", 5, 4990, 81, 81), ("N", 1, 4990, 80, 80),
        ("N", 1, 4991, 50, 50), ("N", 5, 4991, 75, 81),
        ("C", 0, 5001, 0, 258), ("N", 5, 4992, 75, 81),
        ("C", 0, 0, 0, 257), ("N", 5, 4993, 70, 70),
        ("C", 0, 5000, 0, 257), ("N", 6, 5000, 95, 95),
        ("N", 6, 5001, 79, 95), ("R", 0, 0, 0, 256),
        ("N", 6, 0, 88, 88), ("N", 6, 1, 75, 75),
    ]
    events = [(op, fan, tick, raw) for op, fan, tick, raw, _ in cases]
    expected = [result for _, _, _, _, result in cases]
    for trace in itertools.product((0, 80, 85, 93, 255), repeat=5):
        events.extend([("R", 0, 0, 0), ("C", 0, 5000, 0)])
        events.extend(("N", 6, tick, value)
                      for tick, value in zip((0, 1000, 3000, 6000, 11000), trace))

    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        actual = run_events(build_program(directory), events)
        runner = directory / "native_runner"
        subprocess.run(["cc", "-O2", "-std=c11", str(Path(__file__).with_name("policy_runner.c")),
                        "-o", str(runner)], check=True)
        written = "".join(f"{op} {fan} {tick} {pwm}\n" for op, fan, tick, pwm in events)
        replies = subprocess.check_output([runner], input=written, text=True).splitlines()
    codes = {"reset": 256, "ok": 257, "invalid": 258, "-": 259}
    native = [int(reply) if reply.isdecimal() else codes[reply] for reply in replies]
    if actual[:len(cases)] != expected:
        raise AssertionError(("timed ARM fixture", actual[:len(cases)], expected))
    if actual != native:
        raise AssertionError("ARM and host C event results differ")
    print(f"{len(cases)} explicit lifecycle and boundary results passed")
    print(f"{len(events)} ARM event results matched host C, including 3125 five-pass histories")


if __name__ == "__main__":
    main()
