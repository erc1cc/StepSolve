"""The supervisor: forks workers, hands out jobs, enforces deadlines, replaces failures.

The supervisor is single-threaded on purpose: it forks, and forking a process that has
other threads can leave locks held forever in the child. Everything happens in
``poll()``, which the caller runs in its own loop (the worker service's main loop).

Lifecycle of a job: ``submit`` queues it; ``poll`` hands it to an idle worker over that
worker's job pipe and starts its wall-clock deadline; the worker answers on its result
pipe. If the deadline passes first, the worker gets SIGKILL. If a worker dies with a
job in hand, the job is answered with the reason (timeout, CPU limit, memory limit,
crash) and a fresh worker is forked in its place. A job is never silently dropped.
"""

from __future__ import annotations

import contextlib
import errno
import os
import select
import signal
import sys
import time
import traceback
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stepsolve_sandbox import limits as rl
from stepsolve_sandbox import seccomp
from stepsolve_sandbox.cgroups import Cgroups
from stepsolve_sandbox.limits import Limits
from stepsolve_sandbox.protocol import FrameBuffer, FrameError, encode, read_frame, write_all

Handler = Callable[[dict[str, Any]], dict[str, Any]]

EXIT_MEMORY = 3
EXIT_SETUP = 4
EXIT_PROTOCOL = 5


@dataclass(frozen=True)
class JobResult:
    job_id: str
    ok: bool
    value: dict[str, Any] | None = None
    error: str | None = None  # timeout, cpu_limit, memory_limit, crashed, error: ...
    worker_pid: int = 0
    ms: float = 0.0


@dataclass
class _Worker:
    index: int
    pid: int
    job_w: int
    result_r: int
    cgroup: Path | None
    buffer: FrameBuffer
    job: tuple[str, float] | None = None  # (job id, started at)
    jobs_done: int = 0
    oom_before: int = 0
    killed_for: str | None = None
    gone: bool = False  # its job pipe broke; waiting to be reaped

    def available(self, recycle_after: int) -> bool:
        """Free for a job: not busy, not about to exit for recycling, not dead."""
        return self.job is None and not self.gone and self.jobs_done < recycle_after


@dataclass
class Stats:
    jobs: int = 0
    timeouts: int = 0
    cpu_limits: int = 0
    memory_limits: int = 0
    crashes: int = 0
    recycled: int = 0
    forks: int = 0


@dataclass
class Pool:
    handler: Handler
    size: int = 2
    limits: Limits = field(default_factory=Limits)
    warm: Callable[[], None] | None = None
    use_seccomp: bool = True
    cgroups: Cgroups | None = None

    def __post_init__(self) -> None:
        self.workers: dict[int, _Worker] = {}
        self.queue: deque[tuple[str, dict[str, Any]]] = deque()
        self.stats = Stats()
        self.protections: list[str] = []
        self.started = False
        self.closing = False
        self._payloads: dict[str, dict[str, Any]] = {}

    # -- public --------------------------------------------------------------------------

    def start(self) -> None:
        if self.started:
            return
        if self.warm is not None:
            self.warm()  # imports and caches load once, then every fork shares them
        if self.cgroups is None:
            self.cgroups = Cgroups.detect()
        for i in range(self.size):
            self._spawn(i)
        self.started = True

    def submit(self, job_id: str, payload: dict[str, Any]) -> None:
        self.queue.append((job_id, payload))

    def idle(self) -> int:
        """Workers free for a new job, minus jobs already waiting."""
        free = sum(1 for w in self.workers.values() if w.available(self.limits.recycle_after))
        return max(0, free - len(self.queue))

    def poll(self, timeout: float = 0.1) -> list[JobResult]:
        """Dispatch, collect results, enforce deadlines, replace dead workers."""
        results: list[JobResult] = []
        self._dispatch(results)
        busy = {w.result_r: w for w in self.workers.values() if w.job is not None}
        wait = timeout
        now = time.monotonic()
        for w in busy.values():
            assert w.job is not None
            wait = min(wait, max(0.0, w.job[1] + self.limits.wall_seconds - now))
        readable: list[int] = []
        if busy:
            try:
                readable, _, _ = select.select(list(busy), [], [], wait)
            except InterruptedError:
                readable = []
        elif wait > 0:
            time.sleep(wait)
        for fd in readable:
            self._read(busy[fd], results)
        self._enforce_deadlines()
        self._reap(results)
        self._dispatch(results)
        return results

    def run(self, payload: dict[str, Any], job_id: str = "job") -> JobResult:
        """Submit one job and wait for its result (for tests and the CLI)."""
        self.start()
        self.submit(job_id, payload)
        while True:
            for r in self.poll(0.05):
                if r.job_id == job_id:
                    return r

    def status(self) -> dict[str, Any]:
        return {
            "workers": len(self.workers),
            "busy": sum(1 for w in self.workers.values() if w.job is not None),
            "queued": len(self.queue),
            "protections": self.protections,
            "cgroups": self.cgroups is not None,
            "seccomp": self.use_seccomp and seccomp.supported(),
            "stats": self.stats.__dict__.copy(),
        }

    def close(self) -> None:
        self.closing = True
        for w in list(self.workers.values()):
            _close_fd(w.job_w)  # EOF tells an idle worker to exit
        deadline = time.monotonic() + 2
        while self.workers and time.monotonic() < deadline:
            self._reap([])
            time.sleep(0.01)
        for w in list(self.workers.values()):
            _kill(w.pid)
        while self.workers:
            self._reap([])
            time.sleep(0.01)

    # -- supervisor internals -------------------------------------------------------------

    def _spawn(self, index: int) -> None:
        cgroup = self.cgroups.worker(index, self.limits) if self.cgroups else None
        job_r, job_w = os.pipe()
        result_r, result_w = os.pipe()
        keep = {job_r, result_w}
        sys.stdout.flush()
        sys.stderr.flush()
        pid = os.fork()
        if pid == 0:  # child: never returns
            code = EXIT_SETUP
            try:
                code = _worker_main(
                    job_r, result_w, keep, self.handler, self.limits, cgroup, self.use_seccomp
                )
            finally:
                os._exit(code)
        os.close(job_r)
        os.close(result_w)
        os.set_blocking(result_r, False)
        oom = Cgroups.oom_kills(cgroup) if cgroup else 0
        self.workers[pid] = _Worker(
            index, pid, job_w, result_r, cgroup, FrameBuffer(self.limits.max_result), oom_before=oom
        )
        self.stats.forks += 1
        if not self.protections:
            self.protections = self._expected_protections(cgroup)

    def _expected_protections(self, cgroup: Path | None) -> list[str]:
        out = [
            "wall-clock deadline",
            "kill and replace",
            f"recycle after {self.limits.recycle_after}",
        ]
        out.append("rlimits")
        if self.use_seccomp and seccomp.supported():
            out.append("seccomp")
        if cgroup is not None:
            out.append("cgroups")
        return out

    def _dispatch(self, results: list[JobResult]) -> None:
        for w in self.workers.values():
            if not self.queue:
                return
            if not w.available(self.limits.recycle_after):
                continue
            job_id, payload = self.queue.popleft()
            try:
                frame = encode({"id": job_id, "payload": payload}, self.limits.max_payload)
            except FrameError as exc:
                results.append(JobResult(job_id, False, error=f"error: {exc}"))
                continue
            try:
                write_all(w.job_w, frame)
            except OSError:
                # The worker died between jobs and never saw this one: queue it again.
                w.gone = True
                self.queue.appendleft((job_id, payload))
                continue
            w.job = (job_id, time.monotonic())
            self._payloads[job_id] = payload

    def _read(self, w: _Worker, results: list[JobResult]) -> None:
        try:
            chunk = os.read(w.result_r, 1 << 16)
        except BlockingIOError:
            return
        except OSError:
            chunk = b""
        if not chunk:
            return  # EOF: the worker is exiting; _reap handles it
        try:
            frames = w.buffer.feed(chunk)
        except FrameError:
            w.killed_for = "error: result too large"
            _kill(w.pid)
            return
        for frame in frames:
            if w.job is not None and frame.get("id") == w.job[0]:
                self._complete(w, frame, results)

    def _complete(self, w: _Worker, frame: dict[str, Any], results: list[JobResult]) -> None:
        assert w.job is not None
        job_id, started = w.job
        ms = round((time.monotonic() - started) * 1000, 2)
        w.job = None
        if frame.get("exiting"):
            w.gone = True  # it exits after this answer: never hand it another job
        self._payloads.pop(job_id, None)
        w.jobs_done += 1
        self.stats.jobs += 1
        if frame.get("ok"):
            results.append(JobResult(job_id, True, frame.get("value"), worker_pid=w.pid, ms=ms))
            return
        error = str(frame.get("error", "error"))
        if error == "memory_limit":
            self.stats.memory_limits += 1
        results.append(JobResult(job_id, False, error=error, worker_pid=w.pid, ms=ms))

    def _enforce_deadlines(self) -> None:
        now = time.monotonic()
        for w in self.workers.values():
            overdue = w.job is not None and now - w.job[1] > self.limits.wall_seconds
            if overdue and w.killed_for is None:
                w.killed_for = "timeout"
                _kill(w.pid)

    def _reap(self, results: list[JobResult]) -> None:
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if pid == 0:
                return
            w = self.workers.pop(pid, None)
            if w is None:
                continue
            _close_fd(w.job_w)
            self._drain(w, results)  # a result written just before exiting still counts
            _close_fd(w.result_r)
            code = os.waitstatus_to_exitcode(status)
            if w.job is not None and code == 0 and w.killed_for is None:
                # A clean exit with a job in hand: it never read the job. Run it elsewhere.
                job_id, _ = w.job
                self.queue.appendleft((job_id, self._payloads.pop(job_id, {})))
                w.job = None
            if w.job is not None:
                reason = self._death_reason(w, status)
                job_id, started = w.job
                self._payloads.pop(job_id, None)
                ms = round((time.monotonic() - started) * 1000, 2)
                results.append(JobResult(job_id, False, error=reason, worker_pid=pid, ms=ms))
                self.stats.jobs += 1
            elif code == 0 and w.jobs_done >= self.limits.recycle_after:
                self.stats.recycled += 1
            if not self.closing:
                self._spawn(w.index)

    def _drain(self, w: _Worker, results: list[JobResult]) -> None:
        while w.job is not None:
            try:
                chunk = os.read(w.result_r, 1 << 16)
            except OSError:
                return
            if not chunk:
                return
            try:
                frames = w.buffer.feed(chunk)
            except FrameError:
                return
            for frame in frames:
                if w.job is not None and frame.get("id") == w.job[0]:
                    self._complete(w, frame, results)

    def _death_reason(self, w: _Worker, status: int) -> str:
        if w.killed_for is not None:
            if w.killed_for == "timeout":
                self.stats.timeouts += 1
            return w.killed_for
        if w.cgroup is not None and Cgroups.oom_kills(w.cgroup) > w.oom_before:
            self.stats.memory_limits += 1
            return "memory_limit"
        code = os.waitstatus_to_exitcode(status)
        if code == -signal.SIGXCPU:
            self.stats.cpu_limits += 1
            return "cpu_limit"
        if code == EXIT_MEMORY:
            self.stats.memory_limits += 1
            return "memory_limit"
        self.stats.crashes += 1
        if code < 0:
            return f"crashed: signal {signal.Signals(-code).name}"
        return f"crashed: exit {code}"


def _kill(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


def _close_fd(fd: int) -> None:
    try:
        os.close(fd)
    except OSError as exc:
        if exc.errno != errno.EBADF:
            raise


# -- worker side ---------------------------------------------------------------------------


def _worker_main(
    job_r: int,
    result_w: int,
    keep: set[int],
    handler: Handler,
    limits: Limits,
    cgroup: Path | None,
    use_seccomp: bool,
) -> int:
    """Runs in the forked child. Locks itself down, then serves jobs until told to stop."""
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, signal.SIG_DFL)
    signal.signal(signal.SIGXCPU, signal.SIG_DFL)
    if cgroup is not None:
        Cgroups.join(cgroup)
    # Only our two pipes survive; stdio goes to /dev/null so nothing is written to files.
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    _close_all_but(keep | {0, 1, 2})
    rl.apply(limits)
    if use_seccomp and seccomp.supported():
        seccomp.install()
    served = 0
    while served < limits.recycle_after:
        try:
            frame = read_frame(job_r, limits.max_payload + 64)
        except FrameError:
            return EXIT_PROTOCOL
        if frame is None:
            return 0  # the supervisor closed the pipe
        rl.start_job(limits)
        job_id = frame.get("id")
        try:
            out = {"id": job_id, "ok": True, "value": handler(frame["payload"])}
        except MemoryError:
            out = {"id": job_id, "ok": False, "error": "memory_limit", "exiting": True}
            _send(result_w, out, limits)
            return EXIT_MEMORY  # the heap may be in a bad state: start fresh
        except RecursionError:
            out = {"id": job_id, "ok": False, "error": "error: too deeply nested"}
        except Exception as exc:  # noqa: BLE001 - report every failure as a job error
            frames = traceback.extract_tb(exc.__traceback__)
            where = f" at {frames[-1].filename}:{frames[-1].lineno}" if frames else ""
            out = {"id": job_id, "ok": False, "error": f"error: {type(exc).__name__}{where}"}
        _send(result_w, out, limits)
        served += 1
    return 0


def _send(fd: int, obj: dict[str, Any], limits: Limits) -> None:
    try:
        frame = encode(obj, limits.max_result)
    except FrameError:
        frame = encode({"id": obj.get("id"), "ok": False, "error": "error: result too large"}, 1024)
    write_all(fd, frame)


def _close_all_but(keep: set[int]) -> None:
    try:
        fds = [int(n) for n in os.listdir("/proc/self/fd")]
    except OSError:
        fds = list(range(3, 1024))
    for fd in fds:
        if fd not in keep:
            _close_quietly(fd)


def _close_quietly(fd: int) -> None:
    with contextlib.suppress(OSError):
        os.close(fd)
