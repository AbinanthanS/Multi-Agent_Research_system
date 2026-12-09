"""Gemini Embedding Service for RAG vector generation.

Delegates all Gemini API calls to the centralized `app.llm.gemini_client`,
preserving graceful degradation when GEMINI_API_KEY is absent or quota is exhausted.
"""

from __future__ import annotations

import logging

from app.core.errors import GeminiConfigError, GeminiRateLimitError
from app.llm.gemini_client import gemini_client

logger = logging.getLogger("ai_service.embedding")

_TASK_TYPE_DOC = "RETRIEVAL_DOCUMENT"
_TASK_TYPE_QUERY = "RETRIEVAL_QUERY"
_BATCH_SIZE = 50


class EmbeddingService:
    """Singleton service for generating Gemini text embeddings via centralized client."""

    _instance: EmbeddingService | None = None
    _quota_exhausted: bool = False

    def __new__(cls) -> EmbeddingService:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def _is_available(self) -> bool:
        """Check whether centralized Gemini client is configured and not exhausted."""
        if self._quota_exhausted:
            return False
        if not gemini_client.is_configured:
            logger.warning(
                "GEMINI_API_KEY not set — embedding disabled. "
                "RAG will fall back to token-overlap scoring."
            )
            return False
        return True

    async def embed_text(
        self, text: str, task_type: str = _TASK_TYPE_DOC, run_id: str | None = None
    ) -> list[float] | None:
        """Embed a single text string via centralized gemini_client."""
        if not self._is_available():
            return None
        try:
            res = await gemini_client.embed_texts(
                [text],
                task_type=task_type,
                run_id=run_id,
                agent_name="embedding_service",
            )
            return res.vectors[0] if res.vectors else None
        except GeminiRateLimitError:
            self._quota_exhausted = True
            logger.warning(
                "Gemini embedding quota exhausted (429). Tripping circuit breaker — "
                "falling back immediately to fast BM25 token overlap."
            )
            return None
        except GeminiConfigError as exc:
            logger.warning("Gemini embedding configuration error: %s", exc)
            return None
        except Exception as exc:
            logger.error("Embedding call failed: %s", exc)
            return None

    async def embed_query(
        self, query: str, run_id: str | None = None
    ) -> list[float] | None:
        """Embed a search query (uses RETRIEVAL_QUERY task type)."""
        return await self.embed_text(query, task_type=_TASK_TYPE_QUERY, run_id=run_id)

    async def embed_many(
        self, texts: list[str], task_type: str = _TASK_TYPE_DOC, run_id: str | None = None
    ) -> list[list[float] | None]:
        """Embed a list of texts in batches using centralized gemini_client."""
        if not texts or not self._is_available():
            return []

        # Probe with first text to verify quota before bulk requests
        first_emb = await self.embed_text(texts[0], task_type, run_id=run_id)
        if self._quota_exhausted or first_emb is None:
            logger.info(
                "Embedding probe returned None (quota exhausted or unavailable). "
                "Skipping remaining %d passages.",
                len(texts) - 1,
            )
            return [first_emb] + [None] * (len(texts) - 1)

        results: list[list[float] | None] = [first_emb]
        remaining = texts[1:]
        if not remaining:
            return results

        try:
            res = await gemini_client.embed_texts(
                remaining,
                task_type=task_type,
                batch_size=_BATCH_SIZE,
                run_id=run_id,
                agent_name="embedding_service",
            )
            results.extend(res.vectors)
        except GeminiRateLimitError:
            self._quota_exhausted = True
            results.extend([None] * len(remaining))
        except Exception as exc:
            logger.error("Batch embedding failed: %s", exc)
            results.extend([None] * len(remaining))
        return results


# Module-level singleton
embedding_service = EmbeddingService()
