"""A seccomp-BPF filter, assembled by hand and installed with ``prctl``.

No libseccomp: the filter is a short classic-BPF program over ``struct seccomp_data``
(syscall number at offset 0, audit arch at 4, arguments from 16). It is a deny list:
the solver needs the ordinary syscalls of a running Python (read, write, mmap, futex,
openat for reading lazily imported modules, ...), and the dangerous ones are few and
well known.

Refused with EPERM:
  process creation   execve, execveat, fork, vfork, clone (clone3 gets ENOSYS so libc
                     falls back to clone, which is refused)
  network            socket, socketpair, connect, bind, listen, accept, accept4
  other processes    ptrace, process_vm_readv/writev, kill, tkill
  the system         mount, umount2, pivot_root, chroot, unshare, setns, reboot,
                     module loading, kexec, bpf, perf_event_open, userfaultfd,
                     io_uring, keyrings, personality
  the filesystem     opening a file for writing (flags checked on open/openat;
                     openat2 gets ENOSYS), creat, unlink, rename, mkdir, rmdir,
                     link, symlink, chmod, chown, truncate

A syscall from the wrong architecture (or the x32 ABI on x86-64) kills the process,
the standard defence against filter bypass by switching ABIs.

Syscall numbers come from the kernel headers (``asm/unistd_64.h`` on x86-64,
``asm-generic/unistd.h`` on arm64); arm64 has no legacy calls like open or fork.
"""

from __future__ import annotations

import ctypes
import os
import platform
from dataclasses import dataclass

# struct seccomp_data offsets
OFF_NR, OFF_ARCH, OFF_ARGS = 0, 4, 16

# BPF opcodes (classic BPF)
LD_W_ABS = 0x20
JEQ_K = 0x15
JGE_K = 0x35
JSET_K = 0x45
RET_K = 0x06

RET_KILL_PROCESS = 0x80000000
RET_ERRNO = 0x00050000
RET_ALLOW = 0x7FFF0000
EPERM, ENOSYS = 1, 38

AUDIT_ARCH = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
X32_SYSCALL_BIT = 0x40000000

# O_WRONLY | O_RDWR | O_CREAT | O_TRUNC | O_APPEND (same values on both architectures)
WRITE_FLAGS = 0o1 | 0o2 | 0o100 | 0o1000 | 0o2000

PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2

DENY = [
    "execve",
    "execveat",
    "fork",
    "vfork",
    "clone",
    "socket",
    "socketpair",
    "connect",
    "bind",
    "listen",
    "accept",
    "accept4",
    "ptrace",
    "process_vm_readv",
    "process_vm_writev",
    "kill",
    "tkill",
    "mount",
    "umount2",
    "pivot_root",
    "chroot",
    "unshare",
    "setns",
    "reboot",
    "init_module",
    "finit_module",
    "delete_module",
    "kexec_load",
    "bpf",
    "perf_event_open",
    "userfaultfd",
    "io_uring_setup",
    "io_uring_enter",
    "io_uring_register",
    "keyctl",
    "add_key",
    "request_key",
    "personality",
    "creat",
    "unlink",
    "unlinkat",
    "rename",
    "renameat",
    "renameat2",
    "mkdir",
    "mkdirat",
    "rmdir",
    "link",
    "linkat",
    "symlink",
    "symlinkat",
    "chmod",
    "fchmodat",
    "chown",
    "fchownat",
    "truncate",
]
NOT_IMPLEMENTED = ("clone3", "openat2")
# syscall -> index of its flags argument
WRITE_CHECKED = {"open": 1, "openat": 2}

SYSCALLS: dict[str, dict[str, int]] = {
    "x86_64": {
        "execve": 59, "execveat": 322, "fork": 57, "vfork": 58, "clone": 56, "clone3": 435,
        "socket": 41, "socketpair": 53, "connect": 42, "bind": 49, "listen": 50, "accept": 43,
        "accept4": 288, "ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311,
        "kill": 62, "tkill": 200, "mount": 165, "umount2": 166, "pivot_root": 155,
        "chroot": 161, "unshare": 272, "setns": 308, "reboot": 169, "init_module": 175,
        "finit_module": 313, "delete_module": 176, "kexec_load": 246, "bpf": 321,
        "perf_event_open": 298, "userfaultfd": 323, "io_uring_setup": 425,
        "io_uring_enter": 426, "io_uring_register": 427, "keyctl": 250, "add_key": 248,
        "request_key": 249, "personality": 135, "creat": 85, "unlink": 87, "unlinkat": 263,
        "rename": 82, "renameat": 264, "renameat2": 316, "mkdir": 83, "mkdirat": 258,
        "rmdir": 84, "link": 86, "linkat": 265, "symlink": 88, "symlinkat": 266, "chmod": 90,
        "fchmodat": 268, "chown": 92, "fchownat": 260, "truncate": 76, "open": 2,
        "openat": 257, "openat2": 437,
    },
    "aarch64": {
        "execve": 221, "execveat": 281, "clone": 220, "clone3": 435, "socket": 198,
        "socketpair": 199, "connect": 203, "bind": 200, "listen": 201, "accept": 202,
        "accept4": 242, "ptrace": 117, "process_vm_readv": 270, "process_vm_writev": 271,
        "kill": 129, "tkill": 130, "mount": 40, "umount2": 39, "pivot_root": 41, "chroot": 51,
        "unshare": 97, "setns": 268, "reboot": 142, "init_module": 105, "finit_module": 273,
        "delete_module": 106, "kexec_load": 104, "bpf": 280, "perf_event_open": 241,
        "userfaultfd": 282, "io_uring_setup": 425, "io_uring_enter": 426,
        "io_uring_register": 427, "keyctl": 219, "add_key": 217, "request_key": 218,
        "personality": 92, "unlinkat": 35, "renameat": 38, "renameat2": 276, "mkdirat": 34,
        "linkat": 37, "symlinkat": 36, "fchmodat": 53, "fchownat": 54, "truncate": 45,
        "openat": 56, "openat2": 437,
    },
}  # fmt: skip


@dataclass(frozen=True)
class Insn:
    code: int
    k: int
    jt: str | int = 0  # a label, or 0 for "next instruction"
    jf: str | int = 0


class SockFilter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint),
    ]


class SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(SockFilter))]


def machine() -> str:
    m = platform.machine()
    return {"arm64": "aarch64", "amd64": "x86_64"}.get(m, m)


def supported() -> bool:
    return os.name == "posix" and platform.system() == "Linux" and machine() in SYSCALLS


def program(arch: str) -> list[tuple[int, int, int, int]]:
    """The filter for one architecture, as (code, jt, jf, k) tuples."""
    nrs = SYSCALLS[arch]
    body: list[Insn | str] = [
        Insn(LD_W_ABS, OFF_ARCH),
        Insn(JEQ_K, AUDIT_ARCH[arch], 0, "kill"),
        Insn(LD_W_ABS, OFF_NR),
    ]
    if arch == "x86_64":
        body.append(Insn(JGE_K, X32_SYSCALL_BIT, "kill", 0))
    for name, arg in WRITE_CHECKED.items():
        if name in nrs:
            body.append(Insn(JEQ_K, nrs[name], f"check_arg{arg}", 0))
    for name in DENY:
        if name in nrs:
            body.append(Insn(JEQ_K, nrs[name], "eperm", 0))
    for name in NOT_IMPLEMENTED:
        if name in nrs:
            body.append(Insn(JEQ_K, nrs[name], "enosys", 0))
    body.append(Insn(RET_K, RET_ALLOW))
    for arg in sorted(set(WRITE_CHECKED.values())):
        body += [
            f"check_arg{arg}",
            Insn(LD_W_ABS, OFF_ARGS + 8 * arg),  # low 32 bits (little-endian)
            Insn(JSET_K, WRITE_FLAGS, "eperm", 0),
            Insn(RET_K, RET_ALLOW),
        ]
    body += [
        "eperm",
        Insn(RET_K, RET_ERRNO | EPERM),
        "enosys",
        Insn(RET_K, RET_ERRNO | ENOSYS),
        "kill",
        Insn(RET_K, RET_KILL_PROCESS),
    ]
    return _assemble(body)


def _assemble(body: list[Insn | str]) -> list[tuple[int, int, int, int]]:
    labels: dict[str, int] = {}
    pc = 0
    for item in body:
        if isinstance(item, str):
            labels[item] = pc
        else:
            pc += 1
    out = []
    pc = 0
    for item in body:
        if isinstance(item, str):
            continue

        def offset(target: str | int, pc: int = pc) -> int:
            if isinstance(target, int):
                return target
            jump = labels[target] - pc - 1
            if not 0 <= jump <= 255:
                raise ValueError(f"jump to {target} out of range")
            return jump

        out.append((item.code, offset(item.jt), offset(item.jf), item.k))
        pc += 1
    return out


def install() -> None:
    """Lock the calling process down. Irreversible, and inherited by any children."""
    arch = machine()
    insns = program(arch)
    array = (SockFilter * len(insns))(*[SockFilter(c, t, f, k) for c, t, f, k in insns])
    prog = SockFprog(len(insns), array)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(prog), 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_SECCOMP) failed")
