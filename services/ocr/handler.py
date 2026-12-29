"""The Lambda: {"image": <base64 JPEG>} in, {"latex", "confidence", "finished"} out.

Only the API's role may invoke it, always with a picture stepsolve_ai.images has already
cleaned. The model loads while the function starts, not on the first request.
"""

from __future__ import annotations

import base64
from typing import Any

from reader import FormulaReader

model = FormulaReader()


def handle(event: dict[str, Any], context: object) -> dict[str, Any]:
    answer: dict[str, Any] = model.read(base64.b64decode(event["image"], validate=True))
    return answer
