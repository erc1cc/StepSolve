"""One request for more methods, from the AI queue to a check job (phase 7).

    worker ──AiRequest──> AI queue ──> AiService.handle ──Job(task="check")──> jobs queue
                                                                                │
    stored solution <── worker adds the methods that pass <── sandbox checks ───┘

``handle`` never shows anything itself: whatever the model says becomes a check job,
and only the worker's sandbox decides what reaches the student. When there will be no
check (over budget, the model failed), it marks the stored solution's ``more`` as done
so the page stops waiting.

Proposals are saved under the problem as written (``problem_key``) and the prompt
version, not the solver's fingerprint: after a solver change the same problem is
re-checked from the saved proposal for free.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from psycopg.types.json import Jsonb

from stepsolve_ai.budget import Budget
from stepsolve_ai.llm import KIND_WORDS, MAX_TOKENS, PROMPT_VERSION, Model, ModelError
from stepsolve_core import ParseError, parse
from stepsolve_core.jobs import PROPOSAL_KINDS, problem_key
from stepsolve_jobs.cache import SolutionCache
from stepsolve_jobs.contract import AiRequest, Job
from stepsolve_jobs.db import Database
from stepsolve_jobs.queue import JobQueue
from stepsolve_rag.embed import Embedder
from stepsolve_rag.passages import Passage
from stepsolve_rag.store import Corpus

log = logging.getLogger("stepsolve.ai")

K_PASSAGES = 4
VECTOR_TTL_S = 30 * 24 * 3600
WORST_INPUT_TOKENS = 12_000  # system prompt + four passages, generously


def finished(reason: str) -> Any:
    """A change to a stored solution: no more methods are coming."""

    def change(body: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in body.items() if k != "more_since"}
        out["more"] = "off" if reason == "budget" else "done"
        return out

    return change


@dataclass
class Outcome:
    result: str  # proposed | reused | budget | model_error | not_applicable
    detail: str = ""


class AiService:
    def __init__(
        self,
        jobs: JobQueue,
        cache: SolutionCache,
        db: Database | None,
        model: Model,
        embedder: Embedder,
        budget: Budget | None,
        redis_client: Any,
    ) -> None:
        self.jobs = jobs
        self.cache = cache
        self.db = db
        self.corpus = Corpus(db) if db is not None else None
        self.model = model
        self.embedder = embedder
        self.budget = budget
        self.redis = redis_client

    def handle(self, req: AiRequest) -> Outcome:
        try:
            tree = parse(req.latex)
        except ParseError:
            self.cache.amend(req.job, finished("done"))
            return Outcome("not_applicable", "does not parse")
        if req.kind not in PROPOSAL_KINDS:
            self.cache.amend(req.job, finished("done"))
            return Outcome("not_applicable", req.kind)
        key = problem_key(tree)
        saved = self._saved(key)
        if saved is not None:
            proposal, sources = saved
            self._send_check(req, proposal, sources)
            return Outcome("reused")
        if self.budget is not None and not self.budget.allows(WORST_INPUT_TOKENS, MAX_TOKENS):
            self.cache.amend(req.job, finished("budget"))
            return Outcome("budget")
        embed_before = getattr(self.embedder, "tokens", 0)
        passages = self._passages(req, key)
        embed_tokens = getattr(self.embedder, "tokens", 0) - embed_before
        t0 = time.perf_counter()
        try:
            reply = self.model.propose(req.latex, req.kind, req.existing, passages)
        except ModelError as exc:
            self._record(exc.input_tokens, exc.output_tokens, embed_tokens)
            self.cache.amend(req.job, finished("done"))
            log.warning("job %s: model gave nothing usable: %s", req.job[:12], exc)
            return Outcome("model_error", str(exc))
        usd = self._record(reply.input_tokens, reply.output_tokens, embed_tokens)
        sources = [p.citation() for p in passages]
        self._save(key, reply.model, reply.proposal, sources)
        self._send_check(req, reply.proposal, sources)
        log.info(
            "job %s: %d proposed in %.1f s (%d in, %d out tokens, $%s)",
            req.job[:12],
            len(reply.proposal.get("methods", []) or []),
            time.perf_counter() - t0,
            reply.input_tokens,
            reply.output_tokens,
            f"{usd:.5f}",
        )
        return Outcome("proposed")

    def give_up(self, job_id: str) -> None:
        """This request failed on every delivery: stop the page waiting."""
        self.cache.amend(job_id, finished("done"))

    # -- pieces ----------------------------------------------------------------------

    def _passages(self, req: AiRequest, key: str) -> list[Passage]:
        if self.corpus is None:
            return []
        try:
            vector = self._vector(key, f"{KIND_WORDS.get(req.kind, req.kind)}: {req.latex}")
            return [h.passage for h in self.corpus.search(vector, req.kind, K_PASSAGES)]
        except Exception as exc:  # noqa: BLE001 - examples help, but the model can do without
            log.warning("retrieval failed: %s", exc)
            return []

    def _vector(self, key: str, text: str) -> Sequence[float]:
        cache_key = f"qvec:{self.embedder.name}:{key}"
        try:
            raw = self.redis.get(cache_key)
            if raw:
                return [float(x) for x in json.loads(raw)]
        except Exception as exc:  # noqa: BLE001 - a Redis blip only costs an embedding
            log.warning("vector cache read failed: %s", exc)
        (vector,) = self.embedder.embed([text])
        try:
            self.redis.set(cache_key, json.dumps(vector), ex=VECTOR_TTL_S)
        except Exception as exc:  # noqa: BLE001
            log.warning("vector cache write failed: %s", exc)
        return vector

    def _saved(self, key: str) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        if self.db is None:
            return None
        rows = self.db.run(
            "SELECT proposal, sources FROM ai_proposals WHERE problem_key = %s AND prompt = %s",
            (key, PROMPT_VERSION),
        )
        return (dict(rows[0][0]), list(rows[0][1])) if rows else None

    def _save(
        self, key: str, model: str, proposal: dict[str, Any], sources: list[dict[str, Any]]
    ) -> None:
        if self.db is None:
            return
        self.db.run(
            "INSERT INTO ai_proposals (problem_key, prompt, model, proposal, sources)"
            " VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (key, PROMPT_VERSION, model, Jsonb(proposal), Jsonb(sources)),
        )

    def _record(self, tokens_in: int, tokens_out: int, embed_tokens: int) -> Any:
        if self.budget is None:
            return 0
        return self.budget.record(tokens_in, tokens_out, embed_tokens)

    def _send_check(
        self, req: AiRequest, proposal: dict[str, Any], sources: list[dict[str, Any]]
    ) -> None:
        job = Job(
            id=req.job,
            latex=req.latex,
            problem_hash=req.problem_hash,
            solver=req.solver,
            task="check",
            proposal=proposal,
            sources=sources,
        )
        self.jobs.send(job.encode())
