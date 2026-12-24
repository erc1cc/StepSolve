"""A preforked pool of sandboxed worker processes.

The supervisor forks warm workers (the handler's imports are already loaded, so a
worker starts in milliseconds and shares memory with the supervisor until it writes).
Each worker locks itself down before it takes its first job:

- **cgroup v2** (when a delegated subtree is available): its own memory cap, pids.max = 1
  (no forks or threads) and a CPU quota, with OOM kills reported back.
- **rlimits**: address space, CPU seconds per job, no new files, no child processes,
  no core dumps.
- **seccomp** (Linux): a BPF filter that refuses exec, fork/clone, sockets, ptrace,
  mount and namespace calls, signals to other processes, and opening files for writing.

The supervisor enforces a wall-clock deadline per job, kills a worker that overruns
or dies, answers that job with the reason, and forks a replacement. Workers are also
recycled after a fixed number of jobs so memory growth can't accumulate.

Nothing here knows about math: the pool runs any ``handler(dict) -> dict``.
"""

from stepsolve_sandbox.limits import Limits
from stepsolve_sandbox.pool import JobResult, Pool

__all__ = ["JobResult", "Limits", "Pool"]
