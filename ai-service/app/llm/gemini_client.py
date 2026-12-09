"""Centralized Google Gemini Client for ResearchOS.

All agents and services MUST route LLM generation, structured outputs, and
embeddings through this module. Direct instantiation of `genai.Client` elsewhere
in the codebase is prohibited.

Features:
- Official `google-genai` SDK (`from google import genai`)
- Asynchronous generation & embedding calls (`client.aio.models.*`)
- Pydantic-validated structured output generation
- Bounded exponential-backoff retries on transient / rate-limit errors
- Explicit per-call timeouts and normalized domain exceptions
- Token, request, and cost tracking per research run & per agent
- Configurable per-run token and request budget enforcement
- Embedding dimension validation and L2 normalization for MRL outputs
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, TypeVar

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, ValidationError

import app.core.network  # noqa: F401 - ensure IPv4 precedence on Windows
from app.core.config import Settings, get_settings
from app.core.errors import (
    GeminiBudgetExceededError,
    GeminiConfigError,
    GeminiError,
    GeminiRateLimitError,
    GeminiTimeoutError,
)

logger = logging.getLogger("research_os.llm.gemini")

T = TypeVar("T", bound=BaseModel)

# Approximate USD per 1M tokens for common Gemini models (used strictly for estimates)
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.075, 0.30),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 5.00),
    "gemini-embedding-001": (0.02, 0.0),
}

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


@dataclass
class UsageRecord:
    """Usage metrics captured for a single Gemini API invocation."""

    model: str
    operation: str  # generate_text | generate_structured | embed
    run_id: str | None = None
    agent_name: str | None = None
    prompt_name: str | None = None
    prompt_version: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class RunUsageSummary:
    """Aggregated Gemini consumption across a research run."""

    run_id: str
    requests: int = 0
    embedding_requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    by_agent: dict[str, dict[str, int | float]] = field(default_factory=dict)


class UsageTracker:
    """Thread-safe tracker for Gemini token consumption, cost, and run budgets."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: list[UsageRecord] = []
        self._runs: dict[str, RunUsageSummary] = {}

    def _estimate_cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        in_rate, out_rate = _MODEL_PRICING_PER_1M.get(model, (0.15, 0.60))
        return ((input_tokens * in_rate) + (output_tokens * out_rate)) / 1_000_000.0

    def check_budget(self, run_id: str | None, settings: Settings) -> None:
        """Raise GeminiBudgetExceededError if the run has exhausted its quota."""
        if not run_id:
            return
        with self._lock:
            summary = self._runs.get(run_id)
            if not summary:
                return
            if summary.requests >= settings.GEMINI_MAX_REQUESTS_PER_RUN:
                raise GeminiBudgetExceededError(
                    message=(
                        f"Research run {run_id} reached max Gemini requests "
                        f"({settings.GEMINI_MAX_REQUESTS_PER_RUN})."
                    ),
                    details={"run_id": run_id, "requests": summary.requests},
                )
            if summary.total_tokens >= settings.GEMINI_MAX_TOKENS_PER_RUN:
                raise GeminiBudgetExceededError(
                    message=(
                        f"Research run {run_id} reached max Gemini token budget "
                        f"({settings.GEMINI_MAX_TOKENS_PER_RUN})."
                    ),
                    details={"run_id": run_id, "total_tokens": summary.total_tokens},
                )

    def record(self, rec: UsageRecord) -> UsageRecord:
        """Record a completed Gemini call and update run/agent aggregates."""
        if rec.total_tokens == 0 and (rec.input_tokens or rec.output_tokens):
            rec.total_tokens = rec.input_tokens + rec.output_tokens
        if rec.estimated_cost_usd == 0.0 and rec.total_tokens > 0:
            rec.estimated_cost_usd = self._estimate_cost(
                rec.model, rec.input_tokens, rec.output_tokens
            )

        with self._lock:
            self._records.append(rec)
            if rec.run_id:
                summary = self._runs.get(rec.run_id)
                if summary is None:
                    summary = RunUsageSummary(run_id=rec.run_id)
                    self._runs[rec.run_id] = summary
                summary.requests += 1
                if rec.operation == "embed":
                    summary.embedding_requests += 1
                summary.input_tokens += rec.input_tokens
                summary.output_tokens += rec.output_tokens
                summary.total_tokens += rec.total_tokens
                summary.estimated_cost_usd += rec.estimated_cost_usd

                agent_key = rec.agent_name or "unknown"
                if agent_key not in summary.by_agent:
                    summary.by_agent[agent_key] = {
                        "requests": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "total_tokens": 0,
                        "estimated_cost_usd": 0.0,
                    }
                agent_stats = summary.by_agent[agent_key]
                agent_stats["requests"] = int(agent_stats["requests"]) + 1
                agent_stats["input_tokens"] = int(agent_stats["input_tokens"]) + rec.input_tokens
                agent_stats["output_tokens"] = int(agent_stats["output_tokens"]) + rec.output_tokens
                agent_stats["total_tokens"] = int(agent_stats["total_tokens"]) + rec.total_tokens
                agent_stats["estimated_cost_usd"] = (
                    float(agent_stats["estimated_cost_usd"]) + rec.estimated_cost_usd
                )
        return rec

    def get_run_summary(self, run_id: str) -> RunUsageSummary:
        with self._lock:
            return self._runs.get(run_id, RunUsageSummary(run_id=run_id))

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            self._runs.clear()


@dataclass
class GenerationResult:
    """Response envelope for text generation."""

    text: str
    model: str
    usage: UsageRecord
    prompt_name: str | None = None
    prompt_version: str | None = None


@dataclass
class StructuredResult:
    """Response envelope for Pydantic-validated structured generation."""

    parsed: BaseModel
    raw_text: str
    model: str
    usage: UsageRecord
    prompt_name: str | None = None
    prompt_version: str | None = None


@dataclass
class EmbeddingResult:
    """Response envelope for Gemini embeddings with model & dimension provenance."""

    vectors: list[list[float]]
    model: str
    dimensions: int
    created_at: datetime
    usage: UsageRecord


def l2_normalize(vector: list[float]) -> list[float]:
    """Normalize a vector to unit L2 norm (required for truncated MRL embeddings)."""
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0.0:
        return vector
    return [x / norm for x in vector]


def _extract_usage_tokens(response: Any) -> tuple[int, int, int]:
    """Extract (input_tokens, output_tokens, total_tokens) from SDK response."""
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return (0, 0, 0)
    in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
    out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
    total_tok = int(getattr(meta, "total_token_count", 0) or (in_tok + out_tok))
    return (in_tok, out_tok, total_tok)


def _is_retryable_exception(exc: Exception) -> bool:
    """Determine if a Gemini SDK or transport error is transient and safe to retry."""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        return code in _RETRYABLE_STATUS_CODES
    msg = str(exc).upper()
    return any(
        marker in msg
        for marker in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "TIMEOUT", "502", "504")
    )


def _normalize_exception(exc: Exception) -> GeminiError:
    """Map raw SDK or network exceptions to normalized ResearchOS Gemini errors."""
    if isinstance(exc, GeminiError):
        return exc
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return GeminiTimeoutError(message=f"Gemini request timed out: {exc}")
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", 500)
        if code == 429 or "RESOURCE_EXHAUSTED" in str(exc).upper():
            return GeminiRateLimitError(
                message=f"Gemini quota or rate limit exceeded: {exc}",
                details={"status_code": code},
            )
        return GeminiError(
            message=f"Gemini API error (HTTP {code}): {exc}",
            code="GEMINI_API_ERROR",
            status_code=502 if code >= 500 else 400,
            details={"status_code": code},
        )
    msg = str(exc).upper()
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        return GeminiRateLimitError(message=f"Gemini rate limit exceeded: {exc}")
    return GeminiError(message=f"Gemini operation failed: {exc}")


class GeminiClient:
    """Centralized Google Gemini client managing generation, structured outputs, and embeddings."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings_override = settings
        self._sdk_client: genai.Client | None = None
        self._lock = threading.Lock()
        self.usage_tracker = UsageTracker()

    @property
    def settings(self) -> Settings:
        return self._settings_override or get_settings()

    @property
    def is_configured(self) -> bool:
        s = self.settings
        return s.AI_PROVIDER == "gemini" and bool(s.GEMINI_API_KEY)

    def _get_sdk_client(self) -> genai.Client:
        s = self.settings
        if s.AI_PROVIDER != "gemini":
            raise GeminiConfigError(
                message=f"Unsupported AI_PROVIDER '{s.AI_PROVIDER}'. Only 'gemini' is allowed."
            )
        if not s.GEMINI_API_KEY:
            raise GeminiConfigError(
                message="GEMINI_API_KEY is not configured. Set GEMINI_API_KEY to enable AI operations."
            )
        with self._lock:
            if self._sdk_client is None:
                self._sdk_client = genai.Client(api_key=s.GEMINI_API_KEY)
            return self._sdk_client

    def reset_client(self) -> None:
        """Clear cached SDK client and usage tracker (primarily for testing)."""
        with self._lock:
            self._sdk_client = None
        self.usage_tracker.clear()

    async def _execute_with_retry(
        self,
        coro_factory: Any,
        timeout_seconds: float,
        max_retries: int,
    ) -> Any:
        """Execute an async Gemini operation with bounded exponential backoff + jitter."""
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                return await asyncio.wait_for(coro_factory(), timeout=timeout_seconds)
            except Exception as exc:
                last_exc = exc
                if attempt >= max_retries or not _is_retryable_exception(exc):
                    raise _normalize_exception(exc) from exc
                base_delay = min(16.0, 0.5 * (2**attempt))
                jitter = random.uniform(0.0, 0.25 * base_delay)
                delay = base_delay + jitter
                logger.warning(
                    "Transient Gemini error on attempt %d/%d (%s). Retrying in %.2fs...",
                    attempt + 1,
                    max_retries + 1,
                    exc,
                    delay,
                )
                await asyncio.sleep(delay)
        assert last_exc is not None
        raise _normalize_exception(last_exc) from last_exc

    async def generate_text(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_seconds: float | None = None,
        run_id: str | None = None,
        agent_name: str | None = None,
        prompt_name: str | None = None,
        prompt_version: str | None = None,
    ) -> GenerationResult:
        """Generate text asynchronously using Google Gemini."""
        s = self.settings
        self.usage_tracker.check_budget(run_id, s)
        client = self._get_sdk_client()

        active_model = model or s.GEMINI_MODEL
        active_temp = s.GEMINI_TEMPERATURE if temperature is None else temperature
        active_max_tokens = max_output_tokens or s.GEMINI_MAX_OUTPUT_TOKENS
        active_timeout = timeout_seconds or s.GEMINI_TIMEOUT_SECONDS

        cfg = types.GenerateContentConfig(
            temperature=active_temp,
            max_output_tokens=active_max_tokens,
            system_instruction=system_instruction,
        )

        start = asyncio.get_running_loop().time()

        async def _call() -> Any:
            return await client.aio.models.generate_content(
                model=active_model,
                contents=prompt,
                config=cfg,
            )

        response = await self._execute_with_retry(_call, active_timeout, s.GEMINI_MAX_RETRIES)
        latency_ms = (asyncio.get_running_loop().time() - start) * 1000.0

        text = (getattr(response, "text", None) or "").strip()
        if not text:
            raise GeminiError(
                message="Gemini returned an empty text response.",
                code="GEMINI_EMPTY_RESPONSE",
            )

        in_tok, out_tok, total_tok = _extract_usage_tokens(response)
        usage = self.usage_tracker.record(
            UsageRecord(
                model=active_model,
                operation="generate_text",
                run_id=run_id,
                agent_name=agent_name,
                prompt_name=prompt_name,
                prompt_version=prompt_version,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=total_tok,
                latency_ms=latency_ms,
            )
        )
        return GenerationResult(
            text=text,
            model=active_model,
            usage=usage,
            prompt_name=prompt_name,
            prompt_version=prompt_version,
        )

    async def generate_structured(
        self,
        prompt: str,
        response_schema: type[T],
        *,
        system_instruction: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_seconds: float | None = None,
        run_id: str | None = None,
        agent_name: str | None = None,
        prompt_name: str | None = None,
        prompt_version: str | None = None,
    ) -> StructuredResult:
        """Generate structured JSON validated against a Pydantic BaseModel schema."""
        s = self.settings
        self.usage_tracker.check_budget(run_id, s)
        client = self._get_sdk_client()

        active_model = model or s.GEMINI_MODEL
        active_temp = s.GEMINI_TEMPERATURE if temperature is None else temperature
        active_max_tokens = max_output_tokens or s.GEMINI_MAX_OUTPUT_TOKENS
        active_timeout = timeout_seconds or s.GEMINI_TIMEOUT_SECONDS

        cfg = types.GenerateContentConfig(
            temperature=active_temp,
            max_output_tokens=active_max_tokens,
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=response_schema,
        )

        start = asyncio.get_running_loop().time()

        async def _call() -> Any:
            return await client.aio.models.generate_content(
                model=active_model,
                contents=prompt,
                config=cfg,
            )

        response = await self._execute_with_retry(_call, active_timeout, s.GEMINI_MAX_RETRIES)
        latency_ms = (asyncio.get_running_loop().time() - start) * 1000.0

        raw_text = (getattr(response, "text", None) or "").strip()
        parsed_obj = getattr(response, "parsed", None)

        validated: T
        if isinstance(parsed_obj, response_schema):
            validated = parsed_obj
        elif isinstance(parsed_obj, dict):
            try:
                validated = response_schema.model_validate(parsed_obj)
            except ValidationError as exc:
                raise GeminiError(
                    message=f"Gemini structured output failed schema validation: {exc}",
                    code="GEMINI_SCHEMA_VALIDATION_ERROR",
                ) from exc
        else:
            if not raw_text:
                raise GeminiError(
                    message="Gemini returned an empty structured response.",
                    code="GEMINI_EMPTY_RESPONSE",
                )
            try:
                validated = response_schema.model_validate_json(raw_text)
            except ValidationError as exc:
                raise GeminiError(
                    message=f"Gemini JSON output failed schema validation: {exc}",
                    code="GEMINI_SCHEMA_VALIDATION_ERROR",
                    details={"raw_preview": raw_text[:300]},
                ) from exc

        in_tok, out_tok, total_tok = _extract_usage_tokens(response)
        usage = self.usage_tracker.record(
            UsageRecord(
                model=active_model,
                operation="generate_structured",
                run_id=run_id,
                agent_name=agent_name,
                prompt_name=prompt_name,
                prompt_version=prompt_version,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=total_tok,
                latency_ms=latency_ms,
            )
        )
        return StructuredResult(
            parsed=validated,
            raw_text=raw_text or validated.model_dump_json(),
            model=active_model,
            usage=usage,
            prompt_name=prompt_name,
            prompt_version=prompt_version,
        )

    async def embed_texts(
        self,
        texts: list[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        model: str | None = None,
        dimensions: int | None = None,
        timeout_seconds: float | None = None,
        run_id: str | None = None,
        agent_name: str | None = None,
        batch_size: int = 50,
    ) -> EmbeddingResult:
        """Generate validated, normalized embeddings for one or more texts."""
        s = self.settings
        if not texts:
            return EmbeddingResult(
                vectors=[],
                model=model or s.GEMINI_EMBEDDING_MODEL,
                dimensions=dimensions or s.GEMINI_EMBEDDING_DIMENSIONS,
                created_at=datetime.now(UTC),
                usage=UsageRecord(model=model or s.GEMINI_EMBEDDING_MODEL, operation="embed"),
            )

        self.usage_tracker.check_budget(run_id, s)
        client = self._get_sdk_client()

        active_model = model or s.GEMINI_EMBEDDING_MODEL
        active_dims = dimensions or s.GEMINI_EMBEDDING_DIMENSIONS
        active_timeout = timeout_seconds or s.GEMINI_TIMEOUT_SECONDS

        cfg = types.EmbedContentConfig(
            output_dimensionality=active_dims,
            task_type=task_type,
        )

        start = asyncio.get_running_loop().time()
        all_vectors: list[list[float]] = []

        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]

            async def _call(b: list[str] = batch) -> Any:
                return await client.aio.models.embed_content(
                    model=active_model,
                    contents=b if len(b) > 1 else b[0],
                    config=cfg,
                )

            response = await self._execute_with_retry(_call, active_timeout, s.GEMINI_MAX_RETRIES)
            embeddings = getattr(response, "embeddings", None) or []
            if len(embeddings) != len(batch):
                raise GeminiError(
                    message=(
                        f"Gemini embedding count mismatch: expected {len(batch)}, "
                        f"got {len(embeddings)}"
                    ),
                    code="GEMINI_EMBEDDING_COUNT_MISMATCH",
                )
            for emb in embeddings:
                vec = [float(v) for v in emb.values]
                if len(vec) != active_dims:
                    raise GeminiError(
                        message=(
                            f"Gemini embedding dimension mismatch: expected {active_dims}, "
                            f"got {len(vec)}"
                        ),
                        code="GEMINI_EMBEDDING_DIMENSION_MISMATCH",
                    )
                # Normalize vectors when MRL truncation (< 3072 dims) is active
                if active_dims < 3072:
                    vec = l2_normalize(vec)
                all_vectors.append(vec)

        latency_ms = (asyncio.get_running_loop().time() - start) * 1000.0
        est_tokens = sum(max(1, len(t) // 4) for t in texts)
        usage = self.usage_tracker.record(
            UsageRecord(
                model=active_model,
                operation="embed",
                run_id=run_id,
                agent_name=agent_name,
                input_tokens=est_tokens,
                output_tokens=0,
                total_tokens=est_tokens,
                latency_ms=latency_ms,
            )
        )
        return EmbeddingResult(
            vectors=all_vectors,
            model=active_model,
            dimensions=active_dims,
            created_at=datetime.now(UTC),
            usage=usage,
        )

    async def embed_query(
        self,
        query: str,
        *,
        model: str | None = None,
        dimensions: int | None = None,
        run_id: str | None = None,
        agent_name: str | None = None,
    ) -> list[float]:
        """Generate a single normalized query embedding."""
        result = await self.embed_texts(
            [query],
            task_type="RETRIEVAL_QUERY",
            model=model,
            dimensions=dimensions,
            run_id=run_id,
            agent_name=agent_name,
        )
        return result.vectors[0]

    # ── Synchronous convenience wrappers for sync LangGraph nodes ─────────────

    def _run_sync(self, coro: Any) -> Any:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()

    def generate_text_sync(self, prompt: str, **kwargs: Any) -> GenerationResult:
        """Synchronous wrapper around generate_text."""
        return self._run_sync(self.generate_text(prompt, **kwargs))

    def generate_structured_sync(
        self, prompt: str, response_schema: type[T], **kwargs: Any
    ) -> StructuredResult:
        """Synchronous wrapper around generate_structured."""
        return self._run_sync(self.generate_structured(prompt, response_schema, **kwargs))

    def embed_query_sync(self, query: str, **kwargs: Any) -> list[float]:
        """Synchronous wrapper around embed_query."""
        return self._run_sync(self.embed_query(query, **kwargs))


# Canonical singleton instance shared across the entire application
gemini_client = GeminiClient()
