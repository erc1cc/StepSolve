"""The monthly cap on model spending, enforced in the app.

Every call's real token counts are priced and added to this month's row in
``llm_spend`` (Postgres, so it survives restarts and redeploys). Before a call, the
worst case it could cost is added to what has been spent; if that would pass the cap,
there is no call and the student gets the solver's own methods only. Months are UTC.

Prices are settings, per million tokens. The defaults are Claude Haiku 5.5's list
price on the Claude API ($0.10 in, $0.50 out), or with LLM=bedrock that plus Bedrock's
10% regional-endpoint premium. Set LLM_USD_PER_MTOK_IN/OUT if the price changes.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from stepsolve_jobs.db import Database

MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Prices:
    input_per_mtok: Decimal = Decimal("0.10")
    output_per_mtok: Decimal = Decimal("0.50")
    embed_per_mtok: Decimal = Decimal("0.02")  # Titan Text Embeddings V2

    @staticmethod
    def from_env() -> Prices:
        env = os.environ.get
        bedrock = env("LLM") == "bedrock"
        return Prices(
            Decimal(env("LLM_USD_PER_MTOK_IN", "0.11" if bedrock else "0.10")),
            Decimal(env("LLM_USD_PER_MTOK_OUT", "0.55" if bedrock else "0.50")),
            Decimal(env("EMBED_USD_PER_MTOK", "0.02")),
        )

    def cost(self, tokens_in: int, tokens_out: int, embed_tokens: int = 0) -> Decimal:
        return (
            tokens_in * self.input_per_mtok
            + tokens_out * self.output_per_mtok
            + embed_tokens * self.embed_per_mtok
        ) / MILLION


def month(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


class Budget:
    def __init__(
        self,
        db: Database,
        cap_usd: Decimal,
        prices: Prices,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.db = db
        self.cap = cap_usd
        self.prices = prices
        self.clock = clock

    @staticmethod
    def from_env(db: Database) -> Budget:
        return Budget(db, Decimal(os.environ.get("LLM_MONTHLY_CAP_USD", "5")), Prices.from_env())

    def spent(self) -> Decimal:
        rows = self.db.run("SELECT usd FROM llm_spend WHERE month = %s", (month(self.clock()),))
        return Decimal(rows[0][0]) if rows else Decimal(0)

    def allows(self, worst_in: int, worst_out: int) -> bool:
        """Whether a call that could use this many tokens still fits under the cap."""
        return self.spent() + self.prices.cost(worst_in, worst_out) <= self.cap

    def record(
        self, tokens_in: int, tokens_out: int, embed_tokens: int = 0, calls: int = 1
    ) -> Decimal:
        usd = self.prices.cost(tokens_in, tokens_out, embed_tokens)
        self.db.run(
            "INSERT INTO llm_spend (month, usd, calls, input_tokens, output_tokens)"
            " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (month) DO UPDATE SET"
            " usd = llm_spend.usd + EXCLUDED.usd, calls = llm_spend.calls + EXCLUDED.calls,"
            " input_tokens = llm_spend.input_tokens + EXCLUDED.input_tokens,"
            " output_tokens = llm_spend.output_tokens + EXCLUDED.output_tokens",
            (month(self.clock()), usd, calls, tokens_in + embed_tokens, tokens_out),
        )
        return usd
