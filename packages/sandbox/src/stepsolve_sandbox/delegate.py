"""Container entrypoint: set up a delegated cgroup v2 subtree as root, then drop to the
app user and exec the real command.

    python -m stepsolve_sandbox.delegate python -m stepsolve_worker.main

Docker mounts /sys/fs/cgroup read-only. With ``cgroup: private`` (its own cgroup
namespace) and CAP_SYS_ADMIN, a fresh cgroup2 mount here shows only this container's
own subtree, writable, so it can be split per worker without seeing or touching any
other container. Steps:

1. mount cgroup2 on /sys/fs/cgroup (replacing the read-only mount)
2. move this process into stepsolve/supervisor (a cgroup with processes can't hand
   controllers down to children, so the root of the subtree must be empty)
3. enable cpu, memory and pids for the children of the root and of stepsolve/
4. chown stepsolve/ to the app user: it may now create stepsolve/w<N> and move its own
   forked workers into them, and nothing else
5. drop to the app user (clearing every capability) and exec the command

If any step fails (no CAP_SYS_ADMIN, a host without cgroup v2, running outside Docker)
it says why on stderr and still drops privileges and execs, so the pool runs with
rlimits and seccomp only and reports that in its status.
"""

from __future__ import annotations

import ctypes
import os
import pwd
import sys
from pathlib import Path

from stepsolve_sandbox.cgroups import CONTROLLERS, ENV_ROOT

CGROUP_MOUNT = Path("/sys/fs/cgroup")
SUBTREE = "stepsolve"
APP_USER = "app"
MNT_DETACH = 2
MS_NOSUID, MS_NODEV, MS_NOEXEC = 2, 4, 8
PR_SET_NO_NEW_PRIVS = 38


def _log(msg: str) -> None:
    print(f"stepsolve-delegate: {msg}", file=sys.stderr, flush=True)


def _mount_cgroup2(libc: ctypes.CDLL) -> None:
    target = str(CGROUP_MOUNT).encode()
    if libc.umount2(target, MNT_DETACH) != 0:
        raise OSError(ctypes.get_errno(), "umount /sys/fs/cgroup")
    flags = MS_NOSUID | MS_NODEV | MS_NOEXEC
    if libc.mount(b"cgroup2", target, b"cgroup2", flags, None) != 0:
        raise OSError(ctypes.get_errno(), "mount cgroup2")


def setup_cgroups(uid: int, gid: int) -> Path:
    libc = ctypes.CDLL(None, use_errno=True)
    _mount_cgroup2(libc)
    root = CGROUP_MOUNT
    tree = root / SUBTREE
    supervisor = tree / "supervisor"
    supervisor.mkdir(parents=True, exist_ok=True)
    for pid in (root / "cgroup.procs").read_text().split():
        (supervisor / "cgroup.procs").write_text(pid)
    wanted = " ".join(f"+{c}" for c in CONTROLLERS)
    (root / "cgroup.subtree_control").write_text(wanted)
    (tree / "cgroup.subtree_control").write_text(wanted)
    for path in (
        tree,
        tree / "cgroup.procs",
        tree / "cgroup.subtree_control",
        tree / "cgroup.threads",
        supervisor,
        supervisor / "cgroup.procs",
    ):
        os.chown(path, uid, gid)
    return tree


def drop_privileges(uid: int, gid: int) -> None:
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        raise SystemExit("usage: python -m stepsolve_sandbox.delegate COMMAND [ARGS...]")
    if os.geteuid() == 0:
        user = pwd.getpwnam(os.environ.get("STEPSOLVE_APP_USER", APP_USER))
        try:
            tree = setup_cgroups(user.pw_uid, user.pw_gid)
            os.environ[ENV_ROOT] = str(tree)
            _log(f"cgroup v2 subtree {tree} delegated to {user.pw_name}")
        except OSError as exc:
            _log(f"cgroups unavailable ({exc}); running with rlimits and seccomp only")
        drop_privileges(user.pw_uid, user.pw_gid)
    else:
        _log("not root: no cgroup setup")
    os.execvp(args[0], args)  # noqa: S606 - replacing this process is the point


if __name__ == "__main__":
    main()
