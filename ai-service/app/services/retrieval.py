"""Centralized Hybrid RAG Retrieval Subsystem for ResearchOS.

Supports four comparable retrieval strategies:
1. `bm25`: Sparse lexical retrieval via BM25Okapi.
2. `dense`: Dense vector cosine similarity (pgvector or in-memory).
3. `hybrid`: Reciprocal Rank Fusion (RRF) combining dense + sparse rankings.
4. `hybrid_rerank`: Hybrid RRF followed by deterministic multi-signal reranking.

Preserves full source provenance and supports metadata filtering.
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any, Literal

from pydantic import BaseModel, Field
from rank_bm25 import BM25Okapi

from app.core.database import get_db_pool
from app.services.embedding_service import embedding_service

logger = logging.getLogger("research_os.retrieval")

RetrievalMode = Literal["bm25", "dense", "hybrid", "hybrid_rerank"]

_SECTION_WEIGHTS: dict[str, float] = {
    "results": 1.15,
    "evaluation": 1.15,
    "experiments": 1.15,
    "methodology": 1.12,
    "methods": 1.12,
    "abstract": 1.10,
    "limitations": 1.10,
    "discussion": 1.05,
    "conclusion": 1.05,
    "introduction": 1.00,
    "references": 0.65,
}


class RetrievalFilter(BaseModel):
    year_from: int | None = None
    year_to: int | None = None
    sections: list[str] | None = None
    paper_ids: list[str] | None = None


class RetrievedPassage(BaseModel):
    id: str
    paper_id: str | None = None
    passage_index: int | None = None
    text: str
    page_number: int | None = None
    section: str | None = None
    score: float = 0.0
    dense_score: float | None = None
    sparse_score: float | None = None
    rerank_score: float | None = None
    retrieval_mode: str = "hybrid_rerank"
    metadata: dict[str, Any] = Field(default_factory=dict)


def tokenize_for_bm25(text: str) -> list[str]:
    """Tokenize text into lowercased alphanumeric terms (2+ chars)."""
    return re.findall(r"\b[a-zA-Z0-9]{2,}\b", text.lower())


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two embedding vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=False))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _matches_filter(passage: dict[str, Any], filt: RetrievalFilter | None) -> bool:
    if filt is None:
        return True
    if filt.paper_ids is not None and str(passage.get("paper_id")) not in set(filt.paper_ids):
        return False
    if filt.sections is not None:
        allowed_sec = {s.lower() for s in filt.sections}
        p_sec = (passage.get("section") or "").lower()
        if p_sec not in allowed_sec:
            return False
    meta = passage.get("metadata") or {}
    pub_year = passage.get("published_year") or meta.get("published_year")
    if pub_year is not None:
        if filt.year_from is not None and int(pub_year) < filt.year_from:
            return False
        if filt.year_to is not None and int(pub_year) > filt.year_to:
            return False
    elif filt.year_from is not None or filt.year_to is not None:
        return False
    return True


def bm25_search_in_memory(
    query: str,
    passages: list[dict[str, Any]],
    *,
    top_k: int = 10,
    filters: RetrievalFilter | None = None,
) -> list[RetrievedPassage]:
    """Rank passages using BM25Okapi over filtered in-memory passages."""
    filtered = [p for p in passages if _matches_filter(p, filters)]
    if not filtered:
        return []

    query_tokens = tokenize_for_bm25(query)
    if not query_tokens:
        return []

    tokenized_corpus = [tokenize_for_bm25(p.get("text", "")) for p in filtered]
    # Ensure at least one non-empty doc for BM25Okapi
    if not any(tokenized_corpus):
        return []

    bm25 = BM25Okapi(tokenized_corpus)
    raw_scores = bm25.get_scores(query_tokens)

    # Clamp negative BM25 IDF (common on small N=1..3 corpora) and blend with term coverage
    query_set = set(query_tokens)
    scored: list[RetrievedPassage] = []
    for p, raw_s, doc_toks in zip(filtered, raw_scores, tokenized_corpus, strict=True):
        doc_set = set(doc_toks)
        overlap = len(query_set.intersection(doc_set))
        if overlap == 0:
            continue
        coverage = overlap / max(1, len(query_set))
        combined = max(0.0, float(raw_s)) + (0.5 * coverage)
        scored.append(
            RetrievedPassage(
                id=str(p["id"]),
                paper_id=str(p["paper_id"]) if p.get("paper_id") is not None else None,
                passage_index=p.get("passage_index"),
                text=p.get("text", ""),
                page_number=p.get("page_number"),
                section=p.get("section"),
                score=round(combined, 6),
                sparse_score=round(combined, 6),
                retrieval_mode="bm25",
                metadata=p.get("metadata") or {},
            )
        )

    scored.sort(key=lambda item: item.score, reverse=True)
    return scored[:top_k]


def dense_search_in_memory(
    query_embedding: list[float],
    passages: list[dict[str, Any]],
    *,
    top_k: int = 10,
    filters: RetrievalFilter | None = None,
) -> list[RetrievedPassage]:
    """Rank in-memory passages with pre-computed embeddings via cosine similarity."""
    filtered = [p for p in passages if p.get("embedding") and _matches_filter(p, filters)]
    if not filtered or not query_embedding:
        return []

    scored: list[RetrievedPassage] = []
    for p in filtered:
        sim = cosine_similarity(query_embedding, p["embedding"])
        scored.append(
            RetrievedPassage(
                id=str(p["id"]),
                paper_id=str(p["paper_id"]) if p.get("paper_id") is not None else None,
                passage_index=p.get("passage_index"),
                text=p.get("text", ""),
                page_number=p.get("page_number"),
                section=p.get("section"),
                score=round(sim, 6),
                dense_score=round(sim, 6),
                retrieval_mode="dense",
                metadata=p.get("metadata") or {},
            )
        )
    scored.sort(key=lambda item: item.score, reverse=True)
    return scored[:top_k]


async def _fetch_passages_from_db(
    run_id: str,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Load run-scoped passages and paper metadata from PostgreSQL."""
    pool = get_db_pool()
    sql = """
        SELECT
            pp.id,
            pp.paper_id,
            pp.passage_index,
            pp.text,
            pp.page_number,
            pp.section,
            p.title AS paper_title,
            p.published_year,
            p.doi,
            p.url
        FROM paper_passages pp
        JOIN research_run_papers rp ON rp.paper_id = pp.paper_id
        JOIN papers p ON p.id = pp.paper_id
        WHERE rp.run_id = $1
        LIMIT $2
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, run_id, limit)
    return [
        {
            "id": str(r["id"]),
            "paper_id": str(r["paper_id"]),
            "passage_index": r["passage_index"],
            "text": r["text"],
            "page_number": r["page_number"],
            "section": r["section"],
            "published_year": r["published_year"],
            "metadata": {
                "paper_title": r["paper_title"],
                "published_year": r["published_year"],
                "doi": r["doi"],
                "url": r["url"],
            },
        }
        for r in rows
    ]


async def _pgvector_dense_search(
    query_embedding: list[float],
    run_id: str,
    top_k: int = 20,
    filters: RetrievalFilter | None = None,
) -> list[RetrievedPassage]:
    """Execute cosine similarity search in PostgreSQL via pgvector."""
    pool = get_db_pool()
    vec_literal = "[" + ",".join(str(v) for v in query_embedding) + "]"

    conditions = ["rp.run_id = $2", "pp.embedding IS NOT NULL"]
    params: list[Any] = [vec_literal, run_id]
    idx = 3

    if filters:
        if filters.year_from is not None:
            conditions.append(f"p.published_year >= ${idx}")
            params.append(filters.year_from)
            idx += 1
        if filters.year_to is not None:
            conditions.append(f"p.published_year <= ${idx}")
            params.append(filters.year_to)
            idx += 1
        if filters.paper_ids:
            conditions.append(f"pp.paper_id::text = ANY(${idx})")
            params.append(filters.paper_ids)
            idx += 1
        if filters.sections:
            conditions.append(f"LOWER(pp.section) = ANY(${idx})")
            params.append([s.lower() for s in filters.sections])
            idx += 1

    params.append(top_k)
    where_clause = " AND ".join(conditions)
    sql = f"""
        SELECT
            pp.id,
            pp.paper_id,
            pp.passage_index,
            pp.text,
            pp.page_number,
            pp.section,
            p.title AS paper_title,
            p.published_year,
            p.doi,
            p.url,
            1 - (pp.embedding <=> $1::vector) AS score
        FROM paper_passages pp
        JOIN research_run_papers rp ON rp.paper_id = pp.paper_id
        JOIN papers p ON p.id = pp.paper_id
        WHERE {where_clause}
        ORDER BY pp.embedding <=> $1::vector
        LIMIT ${idx}
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, *params)

    return [
        RetrievedPassage(
            id=str(r["id"]),
            paper_id=str(r["paper_id"]),
            passage_index=r["passage_index"],
            text=r["text"],
            page_number=r["page_number"],
            section=r["section"],
            score=round(float(r["score"]), 6),
            dense_score=round(float(r["score"]), 6),
            retrieval_mode="dense",
            metadata={
                "paper_title": r["paper_title"],
                "published_year": r["published_year"],
                "doi": r["doi"],
                "url": r["url"],
            },
        )
        for r in rows
    ]


def reciprocal_rank_fusion(
    dense_results: list[RetrievedPassage],
    sparse_results: list[RetrievedPassage],
    *,
    k: int = 60,
    dense_weight: float = 1.0,
    sparse_weight: float = 1.0,
) -> list[RetrievedPassage]:
    """Merge dense and sparse rankings using Reciprocal Rank Fusion (RRF)."""
    fused: dict[str, RetrievedPassage] = {}
    rrf_scores: dict[str, float] = {}

    for rank, item in enumerate(dense_results, start=1):
        rrf_scores[item.id] = rrf_scores.get(item.id, 0.0) + (dense_weight / (k + rank))
        fused[item.id] = item.model_copy(update={"retrieval_mode": "hybrid"})

    for rank, item in enumerate(sparse_results, start=1):
        rrf_scores[item.id] = rrf_scores.get(item.id, 0.0) + (sparse_weight / (k + rank))
        if item.id in fused:
            fused[item.id].sparse_score = item.sparse_score
        else:
            fused[item.id] = item.model_copy(update={"retrieval_mode": "hybrid"})

    merged = list(fused.values())
    for item in merged:
        item.score = round(rrf_scores[item.id], 6)

    merged.sort(key=lambda x: x.score, reverse=True)
    return merged


def rerank_passages(
    query: str,
    candidates: list[RetrievedPassage],
    *,
    top_k: int = 8,
) -> list[RetrievedPassage]:
    """Deterministic multi-signal reranker combining RRF score, phrase overlap, and section weight."""
    if not candidates:
        return []

    q_tokens = tokenize_for_bm25(query)
    q_bigrams = {
        f"{q_tokens[i]} {q_tokens[i + 1]}" for i in range(len(q_tokens) - 1)
    }
    max_base = max((c.score for c in candidates), default=1.0) or 1.0

    reranked: list[RetrievedPassage] = []
    for c in candidates:
        p_tokens = tokenize_for_bm25(c.text)
        p_token_set = set(p_tokens)
        p_bigrams = {
            f"{p_tokens[i]} {p_tokens[i + 1]}" for i in range(len(p_tokens) - 1)
        }

        norm_base = c.score / max_base
        term_cov = len(set(q_tokens).intersection(p_token_set)) / max(1, len(set(q_tokens)))
        bigram_cov = (
            len(q_bigrams.intersection(p_bigrams)) / max(1, len(q_bigrams))
            if q_bigrams
            else 0.0
        )
        sec_key = (c.section or "").strip().lower()
        sec_weight = _SECTION_WEIGHTS.get(sec_key, 1.0)

        final_score = ((0.55 * norm_base) + (0.25 * term_cov) + (0.20 * bigram_cov)) * sec_weight
        updated = c.model_copy(
            update={
                "rerank_score": round(final_score, 6),
                "score": round(final_score, 6),
                "retrieval_mode": "hybrid_rerank",
            }
        )
        reranked.append(updated)

    reranked.sort(key=lambda x: x.score, reverse=True)
    return reranked[:top_k]


async def retrieve_evidence(
    query: str,
    *,
    run_id: str | None = None,
    passages: list[dict[str, Any]] | None = None,
    mode: RetrievalMode = "hybrid_rerank",
    top_k: int = 8,
    filters: RetrievalFilter | None = None,
) -> list[RetrievedPassage]:
    """Execute centralized retrieval across in-memory passages or PostgreSQL + pgvector."""
    candidate_k = max(top_k * 3, 20)

    # Load corpus from DB if in-memory passages are not provided
    corpus = passages
    use_db = corpus is None and run_id is not None

    sparse_results: list[RetrievedPassage] = []
    dense_results: list[RetrievedPassage] = []

    if mode in ("bm25", "hybrid", "hybrid_rerank"):
        if corpus is not None:
            sparse_results = bm25_search_in_memory(
                query, corpus, top_k=candidate_k, filters=filters
            )
        elif use_db and run_id:
            try:
                db_passages = await _fetch_passages_from_db(run_id)
                sparse_results = bm25_search_in_memory(
                    query, db_passages, top_k=candidate_k, filters=filters
                )
            except Exception as exc:
                logger.warning("DB BM25 fetch failed: %s", exc)

    if mode in ("dense", "hybrid", "hybrid_rerank"):
        query_emb = await embedding_service.embed_query(query, run_id=run_id)
        if query_emb:
            if corpus is not None:
                dense_results = dense_search_in_memory(
                    query_emb, corpus, top_k=candidate_k, filters=filters
                )
            elif use_db and run_id:
                try:
                    dense_results = await _pgvector_dense_search(
                        query_emb, run_id, top_k=candidate_k, filters=filters
                    )
                except Exception as exc:
                    logger.warning("pgvector dense search failed: %s", exc)

    if mode == "bm25":
        return sparse_results[:top_k]
    if mode == "dense":
        return dense_results[:top_k]

    # Hybrid or Hybrid + Rerank
    if dense_results and sparse_results:
        fused = reciprocal_rank_fusion(dense_results, sparse_results)
    elif dense_results:
        fused = [item.model_copy(update={"retrieval_mode": "hybrid"}) for item in dense_results]
    else:
        fused = [item.model_copy(update={"retrieval_mode": "hybrid"}) for item in sparse_results]

    if mode == "hybrid":
        return fused[:top_k]

    return rerank_passages(query, fused, top_k=top_k)
