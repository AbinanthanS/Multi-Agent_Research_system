"""Vector similarity search and embedding persistence facade.

Delegates retrieval to the centralized `app.services.retrieval` subsystem so there
is a single source of truth for dense, sparse, and hybrid RAG retrieval.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.database import get_db_pool
from app.services.embedding_service import embedding_service
from app.services.retrieval import retrieve_evidence

logger = logging.getLogger("ai_service.vector_search")


async def vector_search(
    query: str,
    run_id: str,
    top_k: int = 8,
) -> list[dict[str, Any]]:
    """Retrieve the top-k passages using the centralized hybrid RAG subsystem."""
    results = await retrieve_evidence(
        query,
        run_id=run_id,
        mode="hybrid_rerank",
        top_k=top_k,
    )
    return [
        {
            "id": item.id,
            "paper_id": item.paper_id,
            "text": item.text,
            "page_number": item.page_number,
            "section": item.section,
            "score": item.score,
            "metadata": item.metadata,
        }
        for item in results
    ]


async def embed_and_store_passages(
    passages: list[dict[str, Any]],
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Generate Gemini embeddings for passages and persist them to PostgreSQL if available."""
    if not passages or not embedding_service._is_available():
        return passages

    texts = [p["text"] for p in passages]
    logger.info("Generating embeddings for %d passages…", len(texts))
    vectors = await embedding_service.embed_many(texts, run_id=run_id)

    for passage, vec in zip(passages, vectors, strict=False):
        if vec is not None:
            passage["embedding"] = vec

    valid_vectors = [v for v in vectors if v is not None]
    if not valid_vectors:
        logger.info("No vectors generated (quota or fallback active), continuing with BM25.")
        return passages

    try:
        pool = get_db_pool()
        updated = 0
        async with pool.acquire() as conn:
            for passage, vec in zip(passages, vectors, strict=False):
                if vec is None:
                    continue
                vec_literal = "[" + ",".join(str(v) for v in vec) + "]"
                await conn.execute(
                    "UPDATE paper_passages SET embedding = $1::vector WHERE id = $2",
                    vec_literal,
                    passage["id"],
                )
                updated += 1
        logger.info("Stored embeddings for %d / %d passages", updated, len(passages))
    except Exception as exc:
        logger.info("Database update deferred to caller persistence: %s", exc)

    return passages
