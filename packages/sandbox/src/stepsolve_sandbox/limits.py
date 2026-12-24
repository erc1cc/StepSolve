"""Per-process resource limits (setrlimit), applied by each worker to itself."""

from __future__ import annotations

import resource
from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    memory_mb: int = 512  # resident memory per worker (cgroup memory.max)
    # Address space (RLIMIT_AS) is virtual and always larger than resident memory, so
    # it gets its own, looser cap: it stops a runaway allocation even without cgroups.
    address_space_mb: int = 1536
    cpu_seconds: int = 5  # CPU time per job (RLIMIT_CPU soft limit, raised per job)
    wall_seconds: float = 10.0  # the supervisor kills a job that takes longer
    recycle_after: int = 200  # a worker exits after this many jobs and is replaced
    open_files: int = 64  # RLIMIT_NOFILE
    cpu_quota: float = 1.0  # CPUs per worker (cgroup cpu.max)
    max_payload: int = 64 * 1024  # bytes in one job
    max_result: int = 4 * 1024 * 1024  # bytes in one result


def _set(which: int, soft: int, hard: int | None = None) -> bool:
    hard = soft if hard is None else hard
    try:
        resource.setrlimit(which, (soft, hard))
    except (ValueError, OSError):
        return False
    return True


def apply(limits: Limits) -> list[str]:
    """Apply the fixed limits; returns the names that took effect."""
    applied = []
    mem = limits.address_space_mb * 1024 * 1024
    if _set(resource.RLIMIT_AS, mem):
        applied.append("address space")
    # One job's CPU budget is set by start_job(); the hard limit covers a worker's life.
    hard_cpu = limits.cpu_seconds * (limits.recycle_after + 1) + 10
    if _set(resource.RLIMIT_CPU, limits.cpu_seconds, hard_cpu):
        applied.append("cpu time")
    if _set(resource.RLIMIT_NOFILE, limits.open_files):
        applied.append("open files")
    if _set(resource.RLIMIT_NPROC, 0):
        applied.append("no child processes")
    if _set(resource.RLIMIT_FSIZE, 0):
        applied.append("no file writes")
    if _set(resource.RLIMIT_CORE, 0):
        applied.append("no core dumps")
    return applied


def start_job(limits: Limits) -> None:
    """Give the next job ``cpu_seconds`` more CPU time than this worker has used."""
    used = resource.getrusage(resource.RUSAGE_SELF)
    spent = int(used.ru_utime + used.ru_stime) + 1
    _, hard = resource.getrlimit(resource.RLIMIT_CPU)
    soft = spent + limits.cpu_seconds
    if hard != resource.RLIM_INFINITY:
        soft = min(soft, hard)
    _set(resource.RLIMIT_CPU, soft, hard)
