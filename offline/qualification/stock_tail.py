"""Exercise the stock ARM output tail with a synthetic channel and register window."""

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R5, UC_ARM_REG_R6,
    UC_ARM_REG_SP,
)


IMAGE_HASH = "da585ee0e4b7c3a222db3f57809972cb0b74969bff85945cacd80318eeecc3dc"
CHANNEL = 0x20000
FAN_BANK_SLOT = 0xb498c + 20 * 4
REGISTER = 0x30000 + 19  # archived physical fan 4
HISTORY = 0xc8a74 + 4 * 3
# The HEALTH task maps the shared text at 0x1780000 and its own code at
# 0x10000. This fixture runs HEALTH at its ELF address, 0xdec000.
HEALTH_RUNTIME_TEXT = 0x1780000 + (0xDEC000 - 0x10000)


def channel_lookup(cpu: Uc, address: int, size: int, data: object) -> None:
    """Substitute the platform record lookup for this one physical channel."""
    if cpu.reg_read(UC_ARM_REG_R0) != 3:
        raise ValueError("unexpected channel lookup")
    cpu.reg_write(UC_ARM_REG_R0, CHANNEL)
    cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))


def make_machine(image: bytes) -> Uc:
    """Map stock health code with synthetic RAM, one descriptor and a register sink."""
    if hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        raise ValueError("unsupported reference ELF")
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0, 0x200000)
    cpu.mem_map(0xdec000, 0xad000)
    cpu.mem_write(0xdec000, image[0x3791fc:0x3791fc + 0xacf48])
    # HEALTH boot-table entry +0x70fa0 selects program header 51.
    cpu.mem_map(HEALTH_RUNTIME_TEXT, 0x5000)
    cpu.mem_write(HEALTH_RUNTIME_TEXT, image[0x3B970:0x3B970 + 0x47EC])
    cpu.mem_write(FAN_BANK_SLOT, (REGISTER - 19).to_bytes(4, "little"))
    cpu.mem_write(CHANNEL + 0x30, bytes.fromhex("00000c14000013000000000000000000"))
    cpu.mem_write(CHANNEL + 0x5d, bytes([87]))
    cpu.mem_write(REGISTER, bytes([42]))
    cpu.reg_write(UC_ARM_REG_SP, 0x81000)
    return cpu


def exercise_tail(image: bytes, stock: int, selected: int, mode: str) -> tuple[int, ...]:
    """Observe the stock stores and inject selected data after the history store."""
    cpu = make_machine(image)
    cpu.hook_add(UC_HOOK_CODE, channel_lookup, begin=0xe79fb0, end=0xe79fb0)
    if mode == "failure":
        cpu.mem_write(CHANNEL + 0x33, b"\x00")  # unrecognized register subtype
    if mode in ("skip", "late-skip"):
        cpu.mem_write(CHANNEL + 0x59, b"\x08")
    cpu.reg_write(UC_ARM_REG_R6, 3)
    cpu.reg_write(UC_ARM_REG_R5, stock)
    cpu.emu_start(0xe107d8, 0xe107ec, count=200)
    if cpu.reg_read(UC_ARM_REG_PC) != 0xe107ec:
        raise RuntimeError("history/cache boundary was not reached")
    cpu.reg_write(UC_ARM_REG_R5, selected)
    cpu.emu_start(0xe107ec, 0xe10940, count=500)
    if cpu.reg_read(UC_ARM_REG_PC) != 0xe10940:
        raise RuntimeError("output tail did not finish")
    return (int.from_bytes(cpu.mem_read(HISTORY, 4), "little"),
            cpu.mem_read(CHANNEL + 0x5d, 1)[0], cpu.mem_read(CHANNEL + 0x5c, 1)[0],
            cpu.mem_read(REGISTER, 1)[0], cpu.mem_read(CHANNEL + 0x5a, 1)[0])


def main() -> None:
    """Compare native and candidate data through original instructions on identical inputs."""
    image = Path(sys.argv[1]).read_bytes()
    if hashlib.sha256(image).hexdigest() != IMAGE_HASH:
        raise ValueError("unsupported reference ELF")
    with tempfile.TemporaryDirectory() as directory:
        runner = Path(directory) / "policy_runner"
        subprocess.run(["cc", "-std=c11", str(Path(__file__).with_name("policy_runner.c")),
                        "-o", str(runner)], check=True)
        for operation, mode in (("N", "ordinary"), ("S", "skip"), ("F", "late-skip"),
                                ("F", "failure"),
                                ("E", "exceptional")):
            events = f"C 0 5000 0\nN 4 0 93\n{operation} 4 1 86\n"
            reply = subprocess.check_output([runner], input=events, text=True).splitlines()[-1]
            selected = 86 if reply == "-" else int(reply)
            for label, pwm in (("stock", 86), ("candidate", selected)):
                observed = exercise_tail(image, 86, pwm, mode)
                expected_register = 42 if mode in ("failure", "skip", "late-skip") else pwm
                expected = (86, 87, pwm, expected_register, 8 if mode == "failure" else 0)
                if observed != expected:
                    raise AssertionError((mode, label, observed, expected))
                print(mode, label, observed)


if __name__ == "__main__":
    main()
