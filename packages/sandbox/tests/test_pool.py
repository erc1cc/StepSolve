"""Abuse tests for the sandboxed pool: every attack ends as an answered job, the pool
keeps serving, and no stray process is left behind.

Some protections only exist on Linux (seccomp, RLIMIT_AS) or with a delegated cgroup
(the worker container); those tests skip elsewhere. ``make sandbox-test`` runs the whole
file inside the worker image, where nothing is skipped.
"""

from __future__ import annotations

import os
import platform
import signal
import time
from pathlib import Path
from typing import Any

import pytest

from stepsolve_sandbox import Limits, Pool
from stepsolve_sandbox import seccomp as sc
from stepsolve_sandbox.cgroups import Cgroups

LINUX = platform.system() == "Linux"
linux_only = pytest.mark.skipif(not LINUX, reason="needs Linux (seccomp, RLIMIT_AS)")
needs_cgroups = pytest.mark.skipif(
    Cgroups.detect() is None, reason="needs a delegated cgroup v2 subtree (worker container)"
)
CRASH_SIGNAL = signal.SIGABRT if LINUX else signal.SIGTERM
needs_seccomp = pytest.mark.skipif(not sc.supported(), reason="seccomp needs Linux x86-64/arm64")


def attack(p: dict[str, Any]) -> dict[str, Any]:  # noqa: C901 - one branch per attack
    kind = p["kind"]
    if kind == "echo":
        return {"echo": p.get("value"), "pid": os.getpid()}
    if kind == "loop":
        while True:
            pass
    if kind == "sleep":
        time.sleep(p["seconds"])
        return {"slept": p["seconds"]}
    if kind == "alloc":
        block = bytearray(p["mb"] * 1024 * 1024)
        return {"len": len(block)}
    if kind == "touch":  # allocate and touch pages, so it's resident (cgroup memory)
        chunks = []
        for _ in range(p["mb"]):
            chunks.append(b"x" * (1024 * 1024))
        return {"chunks": len(chunks)}
    if kind == "power":
        return {"digits": len(str(2 ** (10 ** p["exp"])))}
    if kind == "fork":
        made = 0
        for _ in range(50):
            try:
                if os.fork() == 0:
                    os._exit(0)
                made += 1
            except OSError:
                break
        return {"forked": made}
    if kind == "exec":
        import subprocess

        subprocess.run(["/bin/echo", "escaped"], check=True)  # noqa: S603
        return {"ran": True}
    if kind == "socket":
        import socket

        socket.socket().connect(("127.0.0.1", 9))
        return {"connected": True}
    if kind == "write":
        with open(p["path"], "w") as f:  # noqa: PTH123
            f.write("escaped")
        return {"wrote": True}
    if kind == "kill_parent":
        os.kill(os.getppid(), signal.SIGKILL)
        return {"killed": True}
    if kind == "abort":
        if LINUX:
            os.abort()
        # On macOS a real abort pops up Crash Reporter's "Python quit unexpectedly"
        # dialog; any fatal signal exercises the same crash path.
        os.kill(os.getpid(), CRASH_SIGNAL)
    if kind == "big_result":
        return {"blob": "x" * (8 * 1024 * 1024)}
    raise ValueError(kind)


@pytest.fixture
def pool() -> Any:
    p = Pool(attack, size=2, limits=Limits(wall_seconds=3, cpu_seconds=2, recycle_after=50))
    p.start()
    yield p
    p.close()


def healthy(pool: Pool) -> None:
    """The pool still answers ordinary jobs, with all its workers alive."""
    r = pool.run({"kind": "echo", "value": 42}, f"health-{time.monotonic_ns()}")
    assert r.ok and r.value is not None and r.value["echo"] == 42
    assert len(pool.workers) == pool.size


# -- basics ---------------------------------------------------------------------------


def test_echo_and_errors(pool: Pool) -> None:
    healthy(pool)
    bad = pool.run({"kind": "nope"}, "bad")
    assert not bad.ok and bad.error is not None and bad.error.startswith("error: ValueError")
    healthy(pool)


def test_jobs_run_in_parallel(pool: Pool) -> None:
    pool.start()
    t0 = time.monotonic()
    for i in range(4):
        pool.submit(f"s{i}", {"kind": "sleep", "seconds": 0.5})
    done: list[Any] = []
    while len(done) < 4:
        done += pool.poll(0.05)
    assert all(r.ok for r in done)
    assert time.monotonic() - t0 < 1.8  # two workers: about 1 s, not 2 s


def test_workers_are_recycled() -> None:
    p = Pool(attack, size=1, limits=Limits(recycle_after=3))
    try:
        pids = [p.run({"kind": "echo"}, f"e{i}").worker_pid for i in range(7)]
    finally:
        p.close()
    assert len(set(pids)) == 3  # 3 + 3 + 1
    assert p.stats.recycled == 2 and p.stats.crashes == 0


def test_result_too_large(pool: Pool) -> None:
    r = pool.run({"kind": "big_result"}, "big")
    assert not r.ok and r.error == "error: result too large"
    healthy(pool)


def test_payload_too_large(pool: Pool) -> None:
    pool.submit("huge", {"kind": "echo", "value": "x" * (pool.limits.max_payload + 1)})
    results = pool.poll(0.1)
    assert [(r.job_id, r.ok) for r in results] == [("huge", False)]
    healthy(pool)


# -- time ----------------------------------------------------------------------------


def test_infinite_loop_is_stopped(pool: Pool) -> None:
    t0 = time.monotonic()
    r = pool.run({"kind": "loop"}, "loop")
    assert not r.ok and r.error in ("timeout", "cpu_limit")
    assert time.monotonic() - t0 < pool.limits.wall_seconds + 1
    healthy(pool)


def test_cpu_limit_before_wall_clock() -> None:
    p = Pool(attack, size=1, limits=Limits(cpu_seconds=1, wall_seconds=8))
    try:
        r = p.run({"kind": "loop"}, "burn")
        assert not r.ok and r.error == "cpu_limit"
        assert r.ms < 6000
        healthy(p)
    finally:
        p.close()


def test_sleeping_job_hits_the_wall_clock(pool: Pool) -> None:
    r = pool.run({"kind": "sleep", "seconds": 30}, "nap")  # uses no CPU, so only the wall
    assert not r.ok and r.error == "timeout"
    healthy(pool)


def test_huge_exponent(pool: Pool) -> None:
    r = pool.run({"kind": "power", "exp": 12}, "pow")
    assert not r.ok and r.error in ("timeout", "cpu_limit", "memory_limit")
    healthy(pool)


# -- processes -------------------------------------------------------------------------


def test_fork_bomb_is_refused(pool: Pool) -> None:
    r = pool.run({"kind": "fork"}, "fork")
    assert r.ok and r.value == {"forked": 0}, r
    healthy(pool)


def test_exec_is_refused(pool: Pool) -> None:
    r = pool.run({"kind": "exec"}, "exec")
    assert not r.ok
    healthy(pool)


def test_crash_is_reported_and_replaced(pool: Pool) -> None:
    before = set(pool.workers)
    r = pool.run({"kind": "abort"}, "abort")
    assert not r.ok and r.error == f"crashed: signal {CRASH_SIGNAL.name}"
    healthy(pool)
    assert set(pool.workers) != before


def test_worker_killed_from_outside(pool: Pool) -> None:
    pool.submit("victim", {"kind": "sleep", "seconds": 2})
    pool.poll(0.05)
    (busy,) = [w.pid for w in pool.workers.values() if w.job is not None]
    os.kill(busy, signal.SIGKILL)
    results: list[Any] = []
    while not results:
        results = pool.poll(0.05)
    assert results[0].job_id == "victim" and results[0].error == "crashed: signal SIGKILL"
    healthy(pool)


# -- Linux-only protections -----------------------------------------------------------


@linux_only
def test_memory_hog_hits_the_address_space_limit(pool: Pool) -> None:
    r = pool.run({"kind": "alloc", "mb": 4096}, "hog")
    assert not r.ok and r.error == "memory_limit"
    healthy(pool)


@needs_seccomp
def test_network_is_refused(pool: Pool) -> None:
    r = pool.run({"kind": "socket"}, "net")
    assert not r.ok and r.error is not None and "PermissionError" in r.error
    healthy(pool)


@needs_seccomp
def test_file_writes_are_refused(pool: Pool, tmp_path: Any) -> None:
    target = tmp_path / "escape.txt"
    r = pool.run({"kind": "write", "path": str(target)}, "write")
    assert not r.ok and r.error is not None and "PermissionError" in r.error
    assert not target.exists()
    healthy(pool)


@needs_seccomp
def test_cannot_kill_the_supervisor(pool: Pool) -> None:
    r = pool.run({"kind": "kill_parent"}, "regicide")
    assert not r.ok and r.error is not None and "PermissionError" in r.error
    healthy(pool)  # we're still here


@needs_cgroups
def test_cgroup_memory_cap() -> None:
    limits = Limits(memory_mb=128, address_space_mb=4096, wall_seconds=10)
    p = Pool(attack, size=1, limits=limits)
    try:
        p.start()
        assert "cgroups" in p.status()["protections"]
        r = p.run({"kind": "touch", "mb": 400}, "resident")
        assert not r.ok and r.error == "memory_limit"
        healthy(p)
    finally:
        p.close()


@needs_cgroups
def test_status_reports_every_protection(pool: Pool) -> None:
    s = pool.status()
    assert s["cgroups"] and s["seccomp"]
    assert {"rlimits", "seccomp", "cgroups"} <= set(s["protections"])


# -- the filter itself -------------------------------------------------------------------


@pytest.mark.parametrize("arch", sorted(sc.SYSCALLS))
def test_filter_assembles(arch: str) -> None:
    prog = sc.program(arch)
    assert 10 < len(prog) < 255
    assert prog[0] == (sc.LD_W_ABS, 0, 0, sc.OFF_ARCH)
    # every denied call present on this architecture has a jump to the EPERM return
    eperm = len(prog) - 3
    for i, (code, jt, _jf, k) in enumerate(prog):
        if code == sc.JEQ_K and k in {
            sc.SYSCALLS[arch][n] for n in sc.DENY if n in sc.SYSCALLS[arch]
        }:
            assert i + 1 + jt == eperm
    assert prog[-1] == (sc.RET_K, 0, 0, sc.RET_KILL_PROCESS)


@needs_cgroups
def test_runs_unprivileged_after_delegation() -> None:
    """The delegate dropped root: no uid 0 and no capabilities left, even effective ones."""
    assert os.geteuid() != 0 and os.getegid() != 0
    lines = Path("/proc/self/status").read_text().splitlines()
    status = dict(line.split(":\t", 1) for line in lines if ":\t" in line)
    assert int(status["CapEff"], 16) == 0 and int(status["CapPrm"], 16) == 0
    assert status["NoNewPrivs"].strip() == "1"
