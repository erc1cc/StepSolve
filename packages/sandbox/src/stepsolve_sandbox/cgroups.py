"""cgroup v2: one cgroup per worker under a subtree delegated to this (non-root) user.

``delegate.py`` (run as root at container start) mounts a private cgroup2 hierarchy,
creates ``/sys/fs/cgroup/stepsolve`` with the supervisor in ``stepsolve/supervisor``,
enables the controllers and hands the subtree to the app user. Here the supervisor
creates ``stepsolve/w<N>`` for each worker; the worker moves itself in before taking
work. Outside such a container (a laptop, CI), there is no delegated subtree and the
pool runs with rlimits and seccomp only.
"""

from __future__ import annotations

import os
from pathlib import Path

from stepsolve_sandbox.limits import Limits

ENV_ROOT = "STEPSOLVE_CGROUP_ROOT"
CONTROLLERS = ("cpu", "memory", "pids")
CPU_PERIOD_US = 100_000


class Cgroups:
    def __init__(self, root: Path) -> None:
        self.root = root

    @classmethod
    def detect(cls) -> Cgroups | None:
        raw = os.environ.get(ENV_ROOT)
        if not raw:
            return None
        root = Path(raw)
        try:
            enabled = (root / "cgroup.subtree_control").read_text().split()
        except OSError:
            return None
        if not all(c in enabled for c in CONTROLLERS) or not os.access(root, os.W_OK):
            return None
        return cls(root)

    def worker(self, index: int, limits: Limits) -> Path:
        path = self.root / f"w{index}"
        path.mkdir(exist_ok=True)
        (path / "memory.max").write_text(str(limits.memory_mb * 1024 * 1024))
        swap = path / "memory.swap.max"
        if swap.exists():
            swap.write_text("0")
        group = path / "memory.oom.group"
        if group.exists():
            group.write_text("1")
        (path / "pids.max").write_text("1")  # the worker itself: no forks, no threads
        quota = int(limits.cpu_quota * CPU_PERIOD_US)
        (path / "cpu.max").write_text(f"{quota} {CPU_PERIOD_US}")
        return path

    @staticmethod
    def join(path: Path) -> None:
        (path / "cgroup.procs").write_text(str(os.getpid()))

    @staticmethod
    def oom_kills(path: Path) -> int:
        try:
            for line in (path / "memory.events").read_text().splitlines():
                key, _, count = line.partition(" ")
                if key == "oom_kill":
                    return int(count)
        except (OSError, ValueError):
            pass
        return 0
