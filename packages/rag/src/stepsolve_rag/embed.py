"""Text -> unit vectors.

``TitanEmbedder`` calls Amazon Titan Text Embeddings V2 on Bedrock (512 dimensions,
normalized, so cosine distance is a plain dot product). ``HashEmbedder`` is for tests
and the local stack: deterministic and offline, built from hashed word and character
features, so passages that share words still land near each other.

The embedding model's region is its own setting (``EMBED_REGION``): Titan V2 is
documented in us-east-1 for certain, and a cross-region call costs only a few ms.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Protocol

DIMENSIONS = 512
TITAN_MODEL = "amazon.titan-embed-text-v2:0"
TITAN_MAX_CHARS = 20_000  # well under the model's 50,000-character limit


class Embedder(Protocol):
    name: str  # part of the corpus version: other vectors can't be mixed with these

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@dataclass
class TitanEmbedder:
    client: Any  # boto3 bedrock-runtime
    threads: int = 8
    name: str = f"titan-v2-{DIMENSIONS}"
    tokens: int = field(default=0)  # input tokens used, for the spend record
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @staticmethod
    def from_env() -> TitanEmbedder:
        import boto3  # noqa: PLC0415 - only the real embedder needs it
        from botocore.config import Config  # noqa: PLC0415

        region = os.environ.get("EMBED_REGION", "us-east-1")
        config = Config(connect_timeout=3, read_timeout=20, retries={"max_attempts": 4})
        return TitanEmbedder(boto3.client("bedrock-runtime", region_name=region, config=config))

    def _one(self, text: str) -> list[float]:
        body = json.dumps(
            {"inputText": text[:TITAN_MAX_CHARS], "dimensions": DIMENSIONS, "normalize": True}
        )
        resp = self.client.invoke_model(
            modelId=TITAN_MODEL,
            body=body,
            contentType="application/json",
            accept="application/json",
        )
        out = json.loads(resp["body"].read())
        with self._lock:
            self.tokens += int(out.get("inputTextTokenCount", 0))
        return [float(v) for v in out["embedding"]]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if len(texts) <= 1:
            return [self._one(t) for t in texts]
        with ThreadPoolExecutor(self.threads) as pool:
            return list(pool.map(self._one, texts))


@dataclass
class HashEmbedder:
    """Feature hashing: each word and each 3-letter piece adds to one of 512 buckets."""

    name: str = f"hash-{DIMENSIONS}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        v = [0.0] * DIMENSIONS
        words = re.findall(r"[a-z]+|\\[a-z]+|\d+", text.lower())
        features = words + [w[i : i + 3] for w in words if len(w) > 3 for i in range(len(w) - 2)]
        for f in features:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            v[h % DIMENSIONS] += -1.0 if (h >> 32) & 1 else 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]


def from_env() -> Embedder:
    """``EMBEDDER=titan`` in production; the hash embedder otherwise."""
    return TitanEmbedder.from_env() if os.environ.get("EMBEDDER") == "titan" else HashEmbedder()
