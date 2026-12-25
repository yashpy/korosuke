"""Embedders: Ollama (real semantics) with an offline hashing fallback."""
import hashlib
import re
import time
from typing import Protocol

import httpx
import numpy as np

from .cache import Cache, hash_key
from .logs import CallLog


def _normalize_rows(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


class Embedder(Protocol):
    name: str
    # Cosine below this counts as "unrelated"; used to rescale to [0, 1].
    similarity_floor: float

    def embed_documents(self, texts: list[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...


class HashingEmbedder:
    """Deterministic char n-gram hashing. No model; weak semantics. Used offline and in tests."""

    name = "hashing-v1"
    similarity_floor = 0.0

    def __init__(self, dim: int = 2048):
        self.dim = dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float64)
        t = " " + re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip() + " "
        feats = [t[i : i + n] for n in (3, 4) for i in range(len(t) - n + 1)]
        feats += ["w:" + w for w in t.split()] * 2
        for f in feats:
            v[int.from_bytes(hashlib.blake2b(f.encode(), digest_size=4).digest(), "little") % self.dim] += 1
        return v

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return _normalize_rows(np.stack([self._vec(t) for t in texts]))

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed_documents([text])[0]


class OllamaEmbedder:
    """nomic-embed-text via Ollama /api/embed. Per-text results cached by hash."""

    similarity_floor = 0.45  # calibrated for nomic-embed-text on short commands
    PREFIX = "classification: "

    def __init__(self, url: str, model: str, cache: Cache, log: CallLog, timeout: float = 30.0):
        self.url, self.model, self.cache, self.log = url.rstrip("/"), model, cache, log
        self.name = f"ollama:{model}"
        self._http = httpx.Client(timeout=timeout)

    def _embed(self, texts: list[str]) -> np.ndarray:
        keys = [hash_key("embed", self.model, self.PREFIX + t) for t in texts]
        out: list[list[float] | None] = [self.cache.get(k) for k in keys]
        missing = [i for i, v in enumerate(out) if v is None]
        if missing:
            t0 = time.perf_counter()
            r = self._http.post(
                f"{self.url}/api/embed",
                json={"model": self.model, "input": [self.PREFIX + texts[i] for i in missing]},
            )
            r.raise_for_status()
            body = r.json()
            self.log.write(
                kind="embed", model=self.model, n=len(missing),
                prompt_tokens=body.get("prompt_eval_count"),
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
            )
            for i, vec in zip(missing, body["embeddings"]):
                out[i] = vec
                self.cache.set(keys[i], vec)
        return _normalize_rows(np.array(out, dtype=np.float64))

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return self._embed(texts)

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed([text])[0]


def ollama_has_model(url: str, model: str) -> bool:
    try:
        r = httpx.get(f"{url.rstrip('/')}/api/tags", timeout=2.0)
        r.raise_for_status()
        names = {m["name"] for m in r.json().get("models", [])}
        return model in names or f"{model}:latest" in names
    except (httpx.HTTPError, ValueError, KeyError):
        return False
