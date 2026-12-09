"""Literature Discovery, Ingestion, and Hybrid Retrieval API Router."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.providers.discovery import (
    DiscoveryFilters,
    DiscoveryResult,
    discover_papers,
)
from app.services.ingestion import IngestionResult, ingest_papers
from app.services.retrieval import (
    RetrievalFilter,
    RetrievalMode,
    RetrievedPassage,
    retrieve_evidence,
)

router = APIRouter(prefix="/api/v1/papers", tags=["Literature"])


class PaperDiscoverRequest(BaseModel):
    query: str = Field(..., min_length=2, description="Scientific search query")
    domain: str | None = Field(default=None, description="Optional research domain filter")
    year_from: int | None = Field(default=None, ge=1900, le=2100)
    year_to: int | None = Field(default=None, ge=1900, le=2100)
    max_papers: int = Field(default=20, ge=1, le=100)


class PaperIngestRequest(BaseModel):
    run_id: str | None = None
    papers: list[dict[str, Any]] = Field(..., min_length=1)
    max_pdf_papers: int = Field(default=5, ge=0, le=25)
    max_pages_per_pdf: int = Field(default=10, ge=1, le=50)
    generate_embeddings: bool = True


class EvidenceSearchRequest(BaseModel):
    query: str = Field(..., min_length=2)
    run_id: str | None = None
    passages: list[dict[str, Any]] | None = None
    mode: RetrievalMode = "hybrid_rerank"
    top_k: int = Field(default=8, ge=1, le=50)
    filters: RetrievalFilter | None = None


class EvidenceSearchResponse(BaseModel):
    query: str
    mode: RetrievalMode
    count: int
    results: list[RetrievedPassage]


@router.post("/discover", response_model=DiscoveryResult)
async def discover_literature(payload: PaperDiscoverRequest) -> DiscoveryResult:
    """Discover, normalize, deduplicate, and rank papers across academic providers."""
    filters = DiscoveryFilters(
        domain=payload.domain,
        year_from=payload.year_from,
        year_to=payload.year_to,
        max_papers=payload.max_papers,
    )
    return await discover_papers(payload.query, filters=filters)


@router.post("/ingest", response_model=IngestionResult)
async def ingest_literature(payload: PaperIngestRequest) -> IngestionResult:
    """Download PDFs safely, extract structured passages, and generate Gemini embeddings."""
    return await ingest_papers(
        payload.papers,
        run_id=payload.run_id,
        max_pdf_papers=payload.max_pdf_papers,
        max_pages_per_pdf=payload.max_pages_per_pdf,
        generate_embeddings=payload.generate_embeddings,
    )


@router.post("/search", response_model=EvidenceSearchResponse)
async def search_evidence(payload: EvidenceSearchRequest) -> EvidenceSearchResponse:
    """Search passages via BM25, dense pgvector, hybrid RRF, or hybrid+rerank."""
    results = await retrieve_evidence(
        payload.query,
        run_id=payload.run_id,
        passages=payload.passages,
        mode=payload.mode,
        top_k=payload.top_k,
        filters=payload.filters,
    )
    return EvidenceSearchResponse(
        query=payload.query,
        mode=payload.mode,
        count=len(results),
        results=results,
    )
