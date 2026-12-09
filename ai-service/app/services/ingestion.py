"""Canonical Document Ingestion Pipeline for ResearchOS.

Pipeline:
    Paper metadata -> Duplicate guard -> Safe PDF acquisition -> PyMuPDF section extraction
    -> Structure-aware chunking -> Metadata enrichment -> Gemini embeddings -> Persistence
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.providers.discovery import normalize_doi, paper_identity
from app.services.chunking import process_paper_into_passages
from app.services.embedding_service import embedding_service
from app.services.pdf_extractor import (
    download_pdf_safely,
    extract_pdf_pages_and_sections,
)

logger = logging.getLogger("research_os.ingestion")


class IngestedPaperStatus(BaseModel):
    paper_id: str
    title: str
    pdf_attempted: bool = False
    pdf_extracted: bool = False
    pages_extracted: int = 0
    passages_created: int = 0
    embeddings_generated: int = 0
    error: str | None = None


class IngestionResult(BaseModel):
    run_id: str | None = None
    papers_processed: int
    passages: list[dict[str, Any]] = Field(default_factory=list)
    statuses: list[IngestedPaperStatus] = Field(default_factory=list)
    embedding_model: str | None = None
    embedding_dimensions: int | None = None
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def _ensure_paper_id(paper: dict[str, Any]) -> str:
    if paper.get("id"):
        return str(paper["id"])
    ident = paper_identity(paper)
    return str(uuid.uuid5(uuid.NAMESPACE_URL, ident))


async def _ingest_single_paper(
    paper: dict[str, Any],
    *,
    download_pdf: bool,
    max_pages: int,
    semaphore: asyncio.Semaphore,
) -> tuple[list[dict[str, Any]], IngestedPaperStatus]:
    paper_id = _ensure_paper_id(paper)
    title = str(paper.get("title") or "Untitled")
    abstract = paper.get("abstract")
    pdf_url = paper.get("pdf_url")

    status = IngestedPaperStatus(paper_id=paper_id, title=title)
    extracted_pages: list[dict[str, Any]] = []

    if download_pdf and pdf_url:
        status.pdf_attempted = True
        async with semaphore:
            try:
                pdf_bytes = await download_pdf_safely(pdf_url, timeout_secs=15.0)
                pages = extract_pdf_pages_and_sections(pdf_bytes)
                extracted_pages = pages[:max_pages]
                status.pdf_extracted = len(extracted_pages) > 0
                status.pages_extracted = len(extracted_pages)
            except Exception as exc:
                status.error = str(exc)
                logger.warning(
                    "PDF ingestion fallback to abstract for paper %s: %s",
                    paper_id,
                    exc,
                )

    raw_passages = process_paper_into_passages(
        paper_id=paper_id,
        title=title,
        abstract=abstract,
        extracted_pages=extracted_pages,
    )

    source_meta = {
        "paper_title": title,
        "authors": paper.get("authors") or [],
        "published_year": paper.get("published_year"),
        "doi": normalize_doi(paper.get("doi")),
        "url": paper.get("url"),
        "source": paper.get("source"),
    }

    enriched: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for p in raw_passages:
        text_hash = hashlib.sha256(p["text"].strip().encode("utf-8")).hexdigest()
        if text_hash in seen_hashes:
            continue
        seen_hashes.add(text_hash)
        p["published_year"] = paper.get("published_year")
        p["metadata"] = {
            **source_meta,
            "content_hash": text_hash,
        }
        enriched.append(p)

    status.passages_created = len(enriched)
    return enriched, status


async def ingest_papers(
    papers: list[dict[str, Any]],
    *,
    run_id: str | None = None,
    max_pdf_papers: int = 5,
    max_pages_per_pdf: int = 10,
    generate_embeddings: bool = True,
    max_concurrency: int = 3,
) -> IngestionResult:
    """Ingest a list of normalized papers into deduplicated, embedded passages."""
    settings = get_settings()

    # Deduplicate input papers before ingestion
    unique_papers: list[dict[str, Any]] = []
    seen_idents: set[str] = set()
    for p in papers:
        ident = paper_identity(p)
        if ident in seen_idents:
            continue
        seen_idents.add(ident)
        unique_papers.append(p)

    semaphore = asyncio.Semaphore(max_concurrency)
    tasks = [
        _ingest_single_paper(
            p,
            download_pdf=(idx < max_pdf_papers),
            max_pages=max_pages_per_pdf,
            semaphore=semaphore,
        )
        for idx, p in enumerate(unique_papers)
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    all_passages: list[dict[str, Any]] = []
    statuses: list[IngestedPaperStatus] = []

    for idx, res in enumerate(results):
        if isinstance(res, BaseException):
            p = unique_papers[idx]
            statuses.append(
                IngestedPaperStatus(
                    paper_id=_ensure_paper_id(p),
                    title=str(p.get("title") or "Untitled"),
                    error=str(res),
                )
            )
        else:
            passages, st = res
            all_passages.extend(passages)
            statuses.append(st)

    embedded_count = 0
    if generate_embeddings and all_passages and embedding_service._is_available():
        texts = [p["text"] for p in all_passages]
        vectors = await embedding_service.embed_many(texts, run_id=run_id)
        now_iso = datetime.now(UTC).isoformat()
        for passage, vec in zip(all_passages, vectors, strict=False):
            if vec is not None:
                passage["embedding"] = vec
                passage["metadata"]["embedding_model"] = settings.GEMINI_EMBEDDING_MODEL
                passage["metadata"]["embedding_dimensions"] = len(vec)
                passage["metadata"]["embedded_at"] = now_iso
                embedded_count += 1

        # Update per-paper embedding count
        by_paper: dict[str, int] = {}
        for p in all_passages:
            if p.get("embedding") is not None:
                by_paper[p["paper_id"]] = by_paper.get(p["paper_id"], 0) + 1
        for st in statuses:
            st.embeddings_generated = by_paper.get(st.paper_id, 0)

    return IngestionResult(
        run_id=run_id,
        papers_processed=len(unique_papers),
        passages=all_passages,
        statuses=statuses,
        embedding_model=settings.GEMINI_EMBEDDING_MODEL if embedded_count > 0 else None,
        embedding_dimensions=settings.GEMINI_EMBEDDING_DIMENSIONS if embedded_count > 0 else None,
    )
