"""Ollama chat with JSON-schema constrained output, Pydantic validation, cache and call log."""
import json
import time
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .cache import Cache, hash_key
from .logs import CallLog

T = TypeVar("T", bound=BaseModel)


class OllamaLLM:
    def __init__(self, url: str, model: str, cache: Cache, log: CallLog, timeout: float = 60.0):
        self.url, self.model, self.cache, self.log = url.rstrip("/"), model, cache, log
        self._http = httpx.Client(timeout=timeout)

    def structured(self, system: str, prompt: str, schema: type[T]) -> T | None:
        """Return a validated `schema` instance, or None if the model is unavailable or returns junk."""
        js = schema.model_json_schema()
        key = hash_key("chat", self.model, system, prompt, json.dumps(js, sort_keys=True))
        cached = self.cache.get(key)
        if cached is not None:
            self.log.write(kind="chat", model=self.model, cached=True, schema=schema.__name__)
            return schema.model_validate(cached)

        t0 = time.perf_counter()
        try:
            r = self._http.post(
                f"{self.url}/api/chat",
                json={
                    "model": self.model,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    "format": js,
                    "stream": False,
                    "options": {"temperature": 0},
                },
            )
            r.raise_for_status()
            body = r.json()
        except httpx.HTTPError as e:
            self.log.write(kind="chat", model=self.model, error=str(e))
            return None

        self.log.write(
            kind="chat", model=self.model, cached=False, schema=schema.__name__,
            prompt_tokens=body.get("prompt_eval_count"), output_tokens=body.get("eval_count"),
            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
        try:
            obj = schema.model_validate_json(body["message"]["content"])
        except (ValidationError, KeyError):
            return None
        self.cache.set(key, obj.model_dump())
        return obj
