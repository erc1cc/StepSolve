"""The monthly cap on transcription, kept apart from the model's: AWS bills it by the second.

The seconds each recording streams are added to this month's row in ``voice_usage``. A
recording starts only if a full-length one would still fit under the cap.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime

from stepsolve_ai.budget import month
from stepsolve_jobs.db import Database


class VoiceMinutes:
    def __init__(
        self,
        db: Database,
        cap_minutes: float,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.db = db
        self.cap_s = cap_minutes * 60
        self.clock = clock

    @staticmethod
    def from_env(db: Database) -> VoiceMinutes:
        return VoiceMinutes(db, float(os.environ.get("VOICE_MONTHLY_CAP_MIN", "60")))

    def allows(self, seconds: float) -> bool:
        rows = self.db.run(
            "SELECT seconds FROM voice_usage WHERE month = %s", (month(self.clock()),)
        )
        return (float(rows[0][0]) if rows else 0.0) + seconds <= self.cap_s

    def record(self, seconds: float) -> None:
        self.db.run(
            "INSERT INTO voice_usage (month, seconds, recordings) VALUES (%s, %s, 1)"
            " ON CONFLICT (month) DO UPDATE SET"
            " seconds = voice_usage.seconds + EXCLUDED.seconds,"
            " recordings = voice_usage.recordings + 1",
            (month(self.clock()), seconds),
        )
