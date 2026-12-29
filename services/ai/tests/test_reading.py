"""Pictures and speech to LaTeX, with a fake model."""

from __future__ import annotations

import base64
import io
import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from stepsolve_ai.llm import ModelError
from stepsolve_ai.reading import (
    SCHEMA,
    ClaudeReader,
    FakeReader,
    LambdaBackup,
    Paused,
    ReadFailed,
    ReadingService,
    ReadReply,
    describe,
    tidy,
)

from .test_images import encoded, picture

PNG = encoded(picture(), "PNG")


class FakeClient:
    def __init__(self, text: str, stop: str = "end_turn") -> None:
        self.kwargs: dict[str, Any] = {}
        self.resp = SimpleNamespace(
            stop_reason=stop,
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=1200, output_tokens=40),
        )
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.resp


class FakeBudget:
    def __init__(self, allowed: bool = True, broken: bool = False) -> None:
        self.allowed, self.broken = allowed, broken
        self.recorded: list[tuple[int, int]] = []

    def allows(self, worst_in: int, worst_out: int) -> bool:
        if self.broken:
            raise OSError("no database")
        return self.allowed

    def record(self, tokens_in: int, tokens_out: int) -> Decimal:
        self.recorded.append((tokens_in, tokens_out))
        return Decimal(0)


def service(reader: Any, budget: Any = None) -> ReadingService:
    return ReadingService(reader, budget)


def test_the_model_gets_the_cleaned_picture_and_the_schema() -> None:
    client = FakeClient(json.dumps({"problems": ["2x+3=7"]}))
    budget = FakeBudget()
    found = service(ClaudeReader(client, "claude-haiku-5-5"), budget).image(PNG)
    assert found == [{"latex": "2x+3=7", "ok": True}]
    image, text = client.kwargs["messages"][0]["content"]
    assert image["source"]["media_type"] == "image/jpeg" and text["type"] == "text"
    assert base64.b64decode(image["source"]["data"])[:2] == b"\xff\xd8"  # ours, not the PNG
    assert client.kwargs["output_config"]["format"]["schema"] == SCHEMA
    assert client.kwargs["output_config"]["effort"] == "low"
    assert budget.recorded == [(1200, 40)]


def test_over_budget_there_is_no_call() -> None:
    client = FakeClient("{}")
    with pytest.raises(Paused):
        service(ClaudeReader(client, "m"), FakeBudget(allowed=False)).image(PNG)
    with pytest.raises(ReadFailed):  # can't tell what was spent: don't spend
        service(ClaudeReader(client, "m"), FakeBudget(broken=True)).image(PNG)
    assert client.kwargs == {}


@pytest.mark.parametrize(
    ("text", "stop"), [("nope", "end_turn"), ('{"problems": 3}', "end_turn"), ("{}", "refusal")]
)
def test_a_failed_read_is_still_paid_for(text: str, stop: str) -> None:
    budget = FakeBudget()
    with pytest.raises(ReadFailed):
        service(ClaudeReader(FakeClient(text, stop), "m"), budget).image(PNG)
    assert budget.recorded == [(1200, 40)]


class FakeLambda:
    def __init__(self, answer: Any, error: str | None = None) -> None:
        self.answer, self.error = answer, error
        self.payloads: list[Any] = []

    def invoke(self, FunctionName: str, Payload: bytes) -> dict[str, Any]:  # noqa: N803
        self.payloads.append(json.loads(Payload))
        out: dict[str, Any] = {"Payload": io.BytesIO(json.dumps(self.answer).encode())}
        return out | ({"FunctionError": self.error} if self.error else {})


SURE = {"latex": "x+1", "confidence": 0.99, "finished": True}


def test_the_backup_reads_only_when_claude_cannot() -> None:
    fake = FakeLambda(SURE)
    backup = LambdaBackup(fake, "ocr")
    ok = ReadingService(FakeReader(["2x=4"]), cast(Any, FakeBudget()), backup)
    assert ok.image(PNG)[0]["latex"] == "2x=4" and fake.payloads == []
    broke = ReadingService(FakeReader(), cast(Any, FakeBudget(allowed=False)), backup)
    assert broke.image(PNG) == [{"latex": "x+1", "ok": True}]
    assert base64.b64decode(fake.payloads[0]["image"])[:2] == b"\xff\xd8"
    with pytest.raises(Paused):  # it reads pictures, not speech
        broke.speech("x plus one")


@pytest.mark.parametrize(
    "fake",
    [
        FakeLambda(SURE | {"confidence": 0.97}),
        FakeLambda(SURE | {"finished": False}),
        FakeLambda({"errorMessage": "boom"}, error="Unhandled"),
        FakeLambda({}),
    ],
)
def test_an_unsure_or_broken_backup_changes_nothing(fake: FakeLambda) -> None:
    s = ReadingService(FakeReader(), cast(Any, FakeBudget(False)), LambdaBackup(fake, "ocr"))
    with pytest.raises(Paused):
        s.image(PNG)


def test_speech() -> None:
    reader = FakeReader(["x^2"])
    assert service(reader).speech("  x squared ")[0]["latex"] == "x^2"
    assert reader.heard == ["x squared"]
    assert service(reader).speech("   ") == [] and len(reader.heard) == 1


def test_a_network_error_costs_nothing() -> None:
    class Down(FakeReader):
        def image(self, jpeg: bytes) -> ReadReply:
            raise ModelError("APIConnectionError")

    budget = FakeBudget()
    with pytest.raises(ReadFailed):
        service(Down(), budget).image(PNG)
    assert budget.recorded == []


def test_tidying() -> None:
    assert tidy(r"$$\displaystyle \dfrac{1}{2}x = 3.$$") == r"\frac{1}{2}x = 3"
    assert tidy(r"\[ x^2 \]") == "x^2"
    # Matrix rows and \left[ keep their own brackets and backslashes.
    assert tidy(r"\begin{pmatrix}1&2\\3&4\end{pmatrix}") == r"\begin{pmatrix}1&2\\3&4\end{pmatrix}"
    assert tidy(r"\begin{pmatrix}1\\(2)\end{pmatrix}") == r"\begin{pmatrix}1\\(2)\end{pmatrix}"


def test_problems_say_whether_they_parse() -> None:
    out = describe(["x+1", "$x+1$", r"\int x^2", "", "9" * 20_000])
    assert [p["ok"] for p in out] == [True, False]
    assert out[1]["message"]
    assert len(describe([f"x+{i}" for i in range(20)])) == 6
