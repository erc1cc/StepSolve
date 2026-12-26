"""What identifies a solve job: the problem as the student wrote it, and the solver's code.

The canonical hash (``Canonical.hash``) renames variables, so ``d/dx x^2`` and
``d/dt t^2`` share it. That is right for spotting the same problem, but a cached
solution must keep the student's own letters: its steps are written in them. So the
cache key is the *normalized* tree (terms sorted, constants folded) with the original
names, plus a fingerprint of the solver code. Any change to the parser, the solver or
SymPy gives a new fingerprint, which makes every old cache entry unreachable: nothing
has to be flushed by hand.
"""

from __future__ import annotations

import hashlib
from functools import cache
from importlib import metadata
from pathlib import Path

from stepsolve_core.canonical import CANON_VERSION, normalize, serialize
from stepsolve_core.tree import Expr

SANDBOX_STATUS_PREFIX = "worker:sandbox:"

# Problem kinds (canonical.classify) that a model may propose methods for (phase 7):
# those whose steps are plain expressions or equations. Here rather than in
# solve.proposal so the API can read it without importing SymPy.
PROPOSAL_KINDS = frozenset(
    {
        "indefinite_integral",
        "definite_integral",
        "derivative",
        "limit",
        "equation",
        "system",
        "linear_system",
    }
)

# Libraries whose upgrades can change a solution.
SOLVER_LIBRARIES = ("sympy", "mpmath")


@cache
def solver_fingerprint() -> str:
    """A short hash of every source file of this package and the solver libraries'
    versions. The API and the workers are built from the same commit, so they agree."""
    root = Path(__file__).parent
    h = hashlib.sha256(f"canon-v{CANON_VERSION}".encode())
    for path in sorted(root.rglob("*.py")):
        h.update(path.relative_to(root).as_posix().encode() + b"\0")
        h.update(path.read_bytes() + b"\0")
    for lib in SOLVER_LIBRARIES:
        h.update(f"{lib}=={metadata.version(lib)}\0".encode())
    return h.hexdigest()[:16]


def solution_key(tree: Expr, fingerprint: str | None = None) -> str:
    """The cache key and job id for solving ``tree``: 64 hex characters."""
    fp = fingerprint if fingerprint is not None else solver_fingerprint()
    form = serialize(normalize(tree))
    return hashlib.sha256(f"stepsolve-solution|{fp}|{form}".encode()).hexdigest()


def problem_key(tree: Expr) -> str:
    """The problem as written, without the solver fingerprint: what a model's proposed
    methods are filed under, so a solver change re-checks them instead of paying for
    new ones (phase 7)."""
    return hashlib.sha256(f"stepsolve-problem|{serialize(normalize(tree))}".encode()).hexdigest()
