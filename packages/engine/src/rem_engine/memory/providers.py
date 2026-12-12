"""Embedding and LLM providers. Anything that speaks the OpenAI HTTP API works."""

import asyncio
import hashlib
import json
import math
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from rem_engine.core.config import EMBEDDING_DIM, Settings
from rem_engine.core.errors import InvalidModelOutputError, ProviderError
from rem_engine.core.telemetry import LLM_TOKENS, tracer
from rem_engine.memory.text import content_words

_RETRYABLE = {408, 409, 429, 500, 502, 503, 504}


class Embedder(Protocol):
    name: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Offline, deterministic embeddings by signed feature hashing of words, bigrams and trigrams.

    It captures lexical overlap, not meaning. Use a real model in production.
    """

    name = "rem-hashing-v2"  # change it whenever the vectors change, so that sleep re-embeds old memories

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIM
        tokens = content_words(text)
        features = [(f"w:{t}", 1.0) for t in tokens]
        features += [(f"b:{a} {b}", 0.5) for a, b in pairwise(tokens)]
        features += [(f"c:{t[i : i + 3]}", 0.25) for t in tokens for i in range(len(t) - 2)]
        for name, weight in features:
            digest = int.from_bytes(hashlib.blake2b(name.encode(), digest_size=8).digest())
            vector[digest % EMBEDDING_DIM] += weight if digest >> 63 else -weight
        norm = math.sqrt(sum(v * v for v in vector))
        # An all-zero vector has no cosine distance; use a fixed unit vector instead.
        return [v / norm for v in vector] if norm else [1.0] + [0.0] * (EMBEDDING_DIM - 1)


async def _post(
    client: httpx.AsyncClient, path: str, body: dict[str, Any], attempts: int = 3
) -> dict[str, Any]:
    error = "unknown"
    for attempt in range(attempts):
        if attempt:
            await asyncio.sleep(0.5 * 2**attempt)
        try:
            response = await client.post(path, json=body)
        except httpx.TransportError as exc:
            error = type(exc).__name__
            continue
        if response.is_success:
            data: dict[str, Any] = response.json()
            return data
        error = f"HTTP {response.status_code}"
        if response.status_code not in _RETRYABLE:
            break
    raise ProviderError(f"Model provider request to {path} failed: {error}")


def _client(base_url: str, key: str | None, timeout: float) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return httpx.AsyncClient(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout)


class OpenAIEmbedder:
    def __init__(self, base_url: str, api_key: str | None, model: str, timeout: float = 30) -> None:
        self.name = model
        self._client = _client(base_url, api_key, timeout)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 128):
            body = {"model": self.name, "input": texts[start : start + 128], "dimensions": EMBEDDING_DIM}
            data = await _post(self._client, "/embeddings", body)
            vectors += [row["embedding"] for row in sorted(data["data"], key=lambda r: r["index"])]
        if any(len(v) != EMBEDDING_DIM for v in vectors):
            raise ProviderError(f"Embedding model '{self.name}' did not return {EMBEDDING_DIM} dimensions")
        return vectors


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class LLMClient:
    """Chat completions that must satisfy a Pydantic schema."""

    base_url: str
    api_key: str | None
    model: str
    timeout: float = 60
    _http: httpx.AsyncClient = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._http = _client(self.base_url, self.api_key, self.timeout)

    async def structured[T: BaseModel](self, schema: type[T], system: str, user: str, usage: Usage) -> T:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        response_format = {
            "type": "json_schema",
            "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
        }
        problem = ""
        for _ in range(2):  # one answer, one repair
            with tracer.start_as_current_span("chat") as span:
                data = await _post(
                    self._http,
                    "/chat/completions",
                    {
                        "model": self.model,
                        "messages": messages,
                        "response_format": response_format,
                    },
                )
                used = data.get("usage") or {}
                tokens_in, tokens_out = used.get("prompt_tokens", 0), used.get("completion_tokens", 0)
                span.set_attributes(
                    {
                        "gen_ai.request.model": self.model,
                        "gen_ai.usage.input_tokens": tokens_in,
                        "gen_ai.usage.output_tokens": tokens_out,
                    }
                )
            usage.calls += 1
            usage.input_tokens += tokens_in
            usage.output_tokens += tokens_out
            LLM_TOKENS.labels("input").inc(tokens_in)
            LLM_TOKENS.labels("output").inc(tokens_out)
            answer = _message_text(data)
            try:
                return schema.model_validate_json(_strip_fence(answer))
            except ValidationError as exc:
                problem = json.dumps(
                    exc.errors(include_url=False, include_input=False, include_context=False)
                )
                messages += [
                    {"role": "assistant", "content": answer},
                    {
                        "role": "user",
                        "content": f"That did not match the schema: {problem[:2000]}. Return only JSON.",
                    },
                ]
        raise InvalidModelOutputError(
            "The model did not return valid structured output", problem=problem[:500]
        )


def _message_text(data: dict[str, Any]) -> str:
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderError("The model provider returned an unexpected response") from exc


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    return text


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedding_model and settings.embedding_base_url:
        key = settings.embedding_api_key
        return OpenAIEmbedder(
            settings.embedding_base_url, key.get_secret_value() if key else None, settings.embedding_model
        )
    return HashingEmbedder()


def build_llm(settings: Settings, model: str | None = None) -> LLMClient | None:
    name = model or settings.llm_model
    if not (settings.llm_base_url and name):
        return None
    key = settings.llm_api_key
    return LLMClient(
        settings.llm_base_url, key.get_secret_value() if key else None, name, settings.llm_timeout_seconds
    )
