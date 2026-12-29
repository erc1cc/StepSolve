"""The AI service: prompt and reply handling, the spending cap, the request loop, and
the whole path from a solve to checked AI methods in the stored solution (with the real
sandboxed pool and queues on moto, or the local stand-ins under ``make queue-test``)."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from stepsolve_ai.budget import Budget, Prices, month
from stepsolve_ai.llm import (
    DEMO,
    SCHEMA,
    ClaudeModel,
    FakeModel,
    ModelError,
    Reply,
    user_message,
)
from stepsolve_ai.main import Loop, model_from_env
from stepsolve_ai.service import AiService
from stepsolve_core import canonicalize, parse
from stepsolve_core.jobs import solution_key, solver_fingerprint
from stepsolve_jobs.cache import SolutionCache, cache_key
from stepsolve_jobs.contract import AiRequest, Answer, Job, State
from stepsolve_jobs.db import Database
from stepsolve_jobs.store import JobStore
from stepsolve_jobs.testing import LocalAws, local_aws
from stepsolve_rag.embed import HashEmbedder
from stepsolve_rag.passages import Passage
from stepsolve_sandbox import Limits, Pool
from stepsolve_worker.main import Worker
from stepsolve_worker.solver import handle

DB_URL = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL is not set")

PASSAGE = Passage(
    "OpenStax Calculus Volume 2",
    "3.1 Integration by Parts",
    "Using Integration by Parts",
    "example",
    "Problem: Evaluate $\\int x e^x dx$. Solution: ...",
    "https://openstax.org/books/calculus-volume-2/pages/3-1-integration-by-parts",
    "CC BY-NC-SA 4.0",
    ("indefinite_integral",),
    ("by_parts",),
)


class FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str) -> Any:
        return self.kv.get(key)

    def set(self, key: str, value: Any, ex: int | None = None) -> None:
        self.kv[key] = value
        self.ttls[key] = ex or -1

    def ttl(self, key: str) -> int:
        return self.ttls.get(key, -2)


@dataclass
class FakeBudget:
    allow: bool = True
    recorded: list[tuple[int, int, int]] = field(default_factory=list)
    cap: Decimal = Decimal(5)

    def allows(self, worst_in: int, worst_out: int) -> bool:
        return self.allow

    def record(self, tokens_in: int, tokens_out: int, embed_tokens: int = 0) -> Decimal:
        self.recorded.append((tokens_in, tokens_out, embed_tokens))
        return Decimal("0.001")


def request(latex: str, kind: str, existing: list[str] | None = None) -> AiRequest:
    tree = parse(latex)
    return AiRequest(
        solution_key(tree), latex, canonicalize(tree).hash, solver_fingerprint(), kind,
        existing or [],
    )  # fmt: skip


@pytest.fixture
def aws() -> Iterator[LocalAws]:
    with local_aws(visibility_s=2, max_receives=3) as a:
        yield a


def service(aws: LocalAws, model: Any = None, budget: Any = None, redis: Any = None) -> AiService:
    r = redis or FakeRedis()
    return AiService(
        aws.queue(), SolutionCache(r, None), None, model or FakeModel(), HashEmbedder(),
        budget, r,
    )  # fmt: skip


def seed(svc: AiService, req: AiRequest) -> None:
    """A stored solution waiting for more methods, as the worker leaves it."""
    svc.cache.remember(req.job, Answer(True, {"methods": [], "more": "pending"}, None, 1.0))


def stored(svc: AiService, job_id: str) -> dict[str, Any]:
    raw = svc.cache.peek(job_id)
    assert raw is not None and raw.value is not None
    return raw.value


# -- the model ---------------------------------------------------------------------


def test_schema_is_strict_everywhere() -> None:
    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(SCHEMA)
    assert "nullable" not in json.dumps(SCHEMA)


def test_user_message_names_the_problem_methods_and_numbered_passages() -> None:
    text = user_message(
        r"\int x e^x\,dx", "indefinite_integral", ["Integration by parts"], [PASSAGE]
    )
    assert r"$\int x e^x\,dx$" in text and "an indefinite integral" in text
    assert "Integration by parts" in text
    assert "[1] OpenStax Calculus Volume 2, 3.1 Integration by Parts" in text
    assert "no method" in user_message("x=1", "equation", [], [])


def fake_response(text: str, stop: str = "end_turn") -> Any:
    usage = SimpleNamespace(
        input_tokens=900, output_tokens=300, cache_read_input_tokens=100,
        cache_creation_input_tokens=0,
    )  # fmt: skip
    return SimpleNamespace(
        stop_reason=stop,
        usage=usage,
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
    )


class FakeClient:
    def __init__(self, resp: Any = None, error: Exception | None = None) -> None:
        self.resp, self.error = resp, error
        self.kwargs: dict[str, Any] = {}
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.resp


def test_claude_model_sends_the_schema_and_reads_the_json_block() -> None:
    client = FakeClient(fake_response(json.dumps({"methods": []})))
    reply = ClaudeModel(client).propose("x=1", "equation", [], [])
    assert reply == Reply({"methods": []}, 1000, 300, "claude-haiku-5-5")
    assert client.kwargs["model"] == "claude-haiku-5-5"
    fmt = client.kwargs["output_config"]["format"]
    assert fmt == {"type": "json_schema", "schema": SCHEMA}
    assert client.kwargs["output_config"]["effort"] == "medium"
    assert "temperature" not in client.kwargs  # rejected by this model


@pytest.mark.parametrize(
    ("client", "message"),
    [
        (FakeClient(fake_response("{}", stop="refusal")), "stopped: refusal"),
        (FakeClient(fake_response("{}", stop="max_tokens")), "stopped: max_tokens"),
        (FakeClient(fake_response("not json")), "not JSON"),
        (FakeClient(fake_response("[1]")), "not an object"),
        (FakeClient(error=TimeoutError("slow")), "TimeoutError"),
    ],
)
def test_claude_model_failures_are_model_errors_with_their_tokens(
    client: Any, message: str
) -> None:
    with pytest.raises(ModelError, match=message) as info:
        ClaudeModel(client).propose("x=1", "equation", [], [])
    if client.error is None:
        assert info.value.input_tokens == 1000 and info.value.output_tokens == 300


def test_prices_follow_the_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_USD_PER_MTOK_IN", raising=False)
    monkeypatch.delenv("LLM_USD_PER_MTOK_OUT", raising=False)
    monkeypatch.setenv("LLM", "anthropic")
    assert Prices.from_env().input_per_mtok == Decimal("0.10")
    monkeypatch.setenv("LLM", "bedrock")
    assert Prices.from_env().output_per_mtok == Decimal("0.55")


def test_model_from_env_picks_the_provider_and_its_model_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import anthropic

    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("LLM", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    model = model_from_env()
    assert isinstance(model, ClaudeModel) and model.name == "claude-haiku-5-5"
    assert isinstance(model.client, anthropic.Anthropic)
    monkeypatch.setenv("LLM", "bedrock")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")
    model = model_from_env()
    assert isinstance(model, ClaudeModel) and model.name == "anthropic.claude-haiku-5-5"
    monkeypatch.setenv("LLM", "fake")
    assert isinstance(model_from_env(), FakeModel)


# -- the budget ----------------------------------------------------------------------


def test_prices() -> None:
    p = Prices()
    assert p.cost(1_000_000, 0) == Decimal("0.10")
    assert p.cost(0, 1_000_000) == Decimal("0.50")
    assert p.cost(0, 0, 1_000_000) == Decimal("0.02")
    assert month(datetime(2027, 1, 31, 23, 59, tzinfo=UTC)) == "2027-01"


@needs_db
def test_budget_stops_calls_at_the_cap_and_resets_each_month() -> None:
    assert DB_URL
    db = Database(DB_URL)
    db.migrate()
    now = [datetime(2031, 5, 3, tzinfo=UTC)]
    db.run("DELETE FROM llm_spend WHERE month IN ('2031-05', '2031-06')")
    bedrock = Prices(Decimal("0.11"), Decimal("0.55"))
    budget = Budget(db, Decimal("0.01"), bedrock, clock=lambda: now[0])
    assert budget.allows(10_000, 8_000)  # worst case about $0.0055
    budget.record(10_000, 8_000)
    assert budget.spent() == Decimal("0.005500")
    assert not budget.allows(10_000, 8_000)  # would pass $0.01
    now[0] = datetime(2031, 6, 1, tzinfo=UTC)
    assert budget.allows(10_000, 8_000) and budget.spent() == 0


# -- one request -----------------------------------------------------------------


def test_a_proposal_becomes_a_check_job_with_its_sources(aws: LocalAws) -> None:
    req = request(r"\int x e^x\,dx", "indefinite_integral", ["Integration by parts"])
    budget = FakeBudget()
    svc = service(aws, budget=budget)
    seed(svc, req)
    assert svc.handle(req).result == "proposed"
    (body,) = aws.drain(aws.queue())
    job = Job.decode(body)
    assert job.task == "check" and job.id == req.job
    assert job.proposal == DEMO[r"\int x e^x\,dx"]
    assert job.sources == []  # no corpus in this test
    assert budget.recorded == [(1000, 400, 0)]
    assert stored(svc, req.job)["more"] == "pending"  # the check will finish it


def test_kinds_without_proposals_finish_at_once(aws: LocalAws) -> None:
    req = request(r"\det\begin{pmatrix}1&2\\3&4\end{pmatrix}", "determinant")
    model = FakeModel()
    svc = service(aws, model=model)
    seed(svc, req)
    assert svc.handle(req).result == "not_applicable"
    assert model.calls == [] and aws.drain(aws.queue()) == []
    assert stored(svc, req.job)["more"] == "done"


def test_over_the_cap_there_is_no_call(aws: LocalAws) -> None:
    req = request(r"\int x e^x\,dx", "indefinite_integral")
    model = FakeModel()
    svc = service(aws, model=model, budget=FakeBudget(allow=False))
    seed(svc, req)
    assert svc.handle(req).result == "budget"
    assert model.calls == [] and aws.drain(aws.queue()) == []
    assert stored(svc, req.job)["more"] == "off"


def test_a_model_error_finishes_and_still_records_its_tokens(aws: LocalAws) -> None:
    class Broken(FakeModel):
        def propose(self, *args: Any) -> Reply:
            raise ModelError("stopped: refusal", 800, 20)

    budget = FakeBudget()
    req = request("x^2=4", "equation")
    svc = service(aws, model=Broken(), budget=budget)
    seed(svc, req)
    assert svc.handle(req).result == "model_error"
    assert budget.recorded == [(800, 20, 0)]
    assert stored(svc, req.job)["more"] == "done"


def test_the_loop_drops_malformed_retries_failures_then_gives_up(aws: LocalAws) -> None:
    q = aws.ai_queue()
    req = request("x^2=4", "equation")

    class Exploding(FakeModel):
        def propose(self, *args: Any) -> Reply:
            raise RuntimeError("boom")

    svc = service(aws, model=Exploding())
    seed(svc, req)
    loop = Loop(svc, q, aws.settings, FakeRedis(), retry_s=0)
    q.send("garbage")
    loop.step(wait_s=1)
    assert aws.drain(q, 0) == []  # dropped
    q.send(req.encode())
    deadline = time.monotonic() + 30
    while stored(svc, req.job)["more"] == "pending":
        assert time.monotonic() < deadline
        loop.step(wait_s=1)
    assert stored(svc, req.job)["more"] == "done"  # given up after the last delivery


# -- the whole path --------------------------------------------------------------


def test_solve_then_ai_then_check_ends_with_verified_ai_methods(aws: LocalAws) -> None:
    """API's job -> worker solves (pending) -> AI service proposes -> worker checks."""
    latex = r"\int x e^x\,dx"
    tree = parse(latex)
    job = Job(solution_key(tree), latex, canonicalize(tree).hash, solver_fingerprint(), ai=True)
    redis = FakeRedis()
    store = JobStore(aws.dynamodb, aws.settings.table_name, aws.settings.stale_s)
    assert store.create(job)
    aws.queue().send(job.encode())
    pool = Pool(handle, size=1, limits=Limits(wall_seconds=20))
    pool.start()
    try:
        worker = Worker(
            aws.queue(), store, SolutionCache(redis, None), None, pool, redis, "w1",
            aws.settings, aws.ai_queue(), None,
        )  # fmt: skip
        svc = service(aws, redis=redis)
        loop = Loop(svc, aws.ai_queue(), aws.settings, redis)

        def value() -> dict[str, Any] | None:
            raw = redis.get(cache_key(job.id))
            return Answer.decode(raw).value if raw else None

        deadline = time.monotonic() + 60
        while (v := value()) is None or v.get("more") != "done":
            assert time.monotonic() < deadline, "timed out"
            worker.step(idle_wait_s=1)
            loop.step(wait_s=0)
        assert store.get(job.id) is not None and store.get(job.id).state == State.DONE  # type: ignore[union-attr]
        ai = [m for m in v["methods"] if m.get("origin") == "ai"]
        assert [m["name"] for m in ai] == ["Tabular integration"]
        assert all(s["checked"] for s in ai[0]["steps"])
        assert v["methods"][0].get("origin") is None  # SymPy's methods come first
    finally:
        pool.close()
