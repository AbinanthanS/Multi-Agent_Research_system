"""Unified Paper Discovery, Deduplication, and Ranking Service.

Orchestrates concurrent literature searches across arXiv, Semantic Scholar,
and OpenAlex, deduplicates across DOIs and normalized titles, and ranks
papers by relevance, citation signal, and open-access PDF availability.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from typing import Any

from pydantic import BaseModel, Field

from app.core.errors import ServiceUnavailableError
from app.providers.arxiv import search_arxiv
from app.providers.openalex import search_openalex
from app.providers.semantic_scholar import search_semantic_scholar

logger = logging.getLogger("research_os.providers.discovery")


class DiscoveryFilters(BaseModel):
    domain: str | None = None
    year_from: int | None = Field(default=None, ge=1900, le=2100)
    year_to: int | None = Field(default=None, ge=1900, le=2100)
    max_papers: int = Field(default=20, ge=1, le=100)


class NormalizedPaper(BaseModel):
    id: str | None = None
    source: str
    source_id: str
    doi: str | None = None
    title: str
    abstract: str | None = None
    authors: list[str] = Field(default_factory=list)
    published_year: int | None = None
    url: str | None = None
    pdf_url: str | None = None
    relevance_score: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProviderStatus(BaseModel):
    status: str  # succeeded | failed
    count: int


class DiscoveryResult(BaseModel):
    query: str
    discovered_count: int
    papers: list[NormalizedPaper]
    providers: dict[str, ProviderStatus]
    warnings: list[dict[str, str]] = Field(default_factory=list)


def normalize_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    cleaned = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi.strip(), flags=re.IGNORECASE).lower()
    return cleaned or None


def _normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", title.lower())


def paper_identity(paper: dict[str, Any] | NormalizedPaper) -> str:
    """Compute canonical deduplication key preferring DOI over source:source_id."""
    doi = paper.doi if isinstance(paper, NormalizedPaper) else paper.get("doi")
    norm_doi = normalize_doi(doi)
    if norm_doi:
        return f"doi:{norm_doi}"
    source = paper.source if isinstance(paper, NormalizedPaper) else paper.get("source", "unknown")
    source_id = paper.source_id if isinstance(paper, NormalizedPaper) else paper.get("source_id", "")
    return f"{source}:{source_id}"


def compute_relevance_score(query: str, paper: dict[str, Any]) -> float:
    """Compute deterministic [0, 1] relevance score from query match, citations, and PDF presence."""
    q_tokens = set(re.findall(r"\b[a-z0-9]{3,}\b", query.lower()))
    title = (paper.get("title") or "").lower()
    abstract = (paper.get("abstract") or "").lower()
    text_tokens = set(re.findall(r"\b[a-z0-9]{3,}\b", f"{title} {abstract}"))

    lexical = (
        len(q_tokens.intersection(text_tokens)) / max(1, len(q_tokens))
        if q_tokens
        else 0.5
    )
    title_bonus = (
        len(q_tokens.intersection(set(re.findall(r"\b[a-z0-9]{3,}\b", title)))) / max(1, len(q_tokens))
        if q_tokens
        else 0.0
    )
    meta = paper.get("metadata") or {}
    citations = meta.get("citationCount") or meta.get("citedByCount") or 0
    citation_signal = min(1.0, (citations / 500.0)) if isinstance(citations, (int, float)) and citations > 0 else 0.0
    pdf_bonus = 0.08 if paper.get("pdf_url") else 0.0
    abstract_bonus = 0.07 if paper.get("abstract") else 0.0

    score = (0.50 * lexical) + (0.25 * title_bonus) + (0.10 * citation_signal) + pdf_bonus + abstract_bonus
    return round(min(1.0, max(0.0, score)), 4)


def deduplicate_and_rank_papers(
    provider_lists: list[list[dict[str, Any]]],
    query: str,
    limit: int,
) -> list[NormalizedPaper]:
    """Interleave providers, deduplicate by DOI & normalized title, and sort by relevance."""
    merged: list[NormalizedPaper] = []
    seen_identities: set[str] = set()
    seen_titles: dict[str, int] = {}

    max_len = max((len(lst) for lst in provider_lists), default=0)

    for idx in range(max_len):
        for plist in provider_lists:
            if idx >= len(plist):
                continue
            raw = plist[idx]
            ident = paper_identity(raw)
            title_key = _normalize_title_key(raw.get("title", ""))

            if ident in seen_identities:
                continue

            # If exact normalized title already exists, enrich missing fields (e.g. pdf_url or doi)
            if title_key and title_key in seen_titles:
                existing = merged[seen_titles[title_key]]
                if not existing.pdf_url and raw.get("pdf_url"):
                    existing.pdf_url = raw["pdf_url"]
                if not existing.doi and raw.get("doi"):
                    existing.doi = normalize_doi(raw["doi"])
                if not existing.abstract and raw.get("abstract"):
                    existing.abstract = raw["abstract"]
                continue

            seen_identities.add(ident)
            if title_key:
                seen_titles[title_key] = len(merged)

            norm = NormalizedPaper(
                id=str(raw.get("id") or uuid.uuid5(uuid.NAMESPACE_URL, ident)),
                source=raw["source"],
                source_id=str(raw["source_id"]),
                doi=normalize_doi(raw.get("doi")),
                title=raw["title"],
                abstract=raw.get("abstract"),
                authors=raw.get("authors") or [],
                published_year=raw.get("published_year"),
                url=raw.get("url"),
                pdf_url=raw.get("pdf_url"),
                relevance_score=compute_relevance_score(query, raw),
                metadata=raw.get("metadata") or {},
            )
            merged.append(norm)

    merged.sort(key=lambda p: p.relevance_score, reverse=True)
    return merged[:limit]


async def discover_papers(
    query: str,
    filters: DiscoveryFilters | None = None,
) -> DiscoveryResult:
    """Concurrently search arXiv, Semantic Scholar, and OpenAlex with deduplication and ranking."""
    cfg = filters or DiscoveryFilters()
    limit = cfg.max_papers

    tasks = [
        search_arxiv(
            query,
            domain=cfg.domain,
            year_from=cfg.year_from,
            year_to=cfg.year_to,
            limit=limit,
        ),
        search_semantic_scholar(
            query,
            domain=cfg.domain,
            year_from=cfg.year_from,
            year_to=cfg.year_to,
            limit=limit,
        ),
        search_openalex(
            query,
            domain=cfg.domain,
            year_from=cfg.year_from,
            year_to=cfg.year_to,
            limit=limit,
        ),
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)
    provider_names = ["arxiv", "semantic_scholar", "openalex"]

    succeeded_lists: list[list[dict[str, Any]]] = []
    providers_status: dict[str, ProviderStatus] = {}
    warnings: list[dict[str, str]] = []
    failures: list[str] = []

    for name, res in zip(provider_names, results, strict=True):
        if isinstance(res, BaseException):
            logger.warning("Provider %s failed during discovery: %s", name, res)
            providers_status[name] = ProviderStatus(status="failed", count=0)
            warnings.append({"provider": name, "message": str(res)})
            failures.append(f"{name}: {res}")
            succeeded_lists.append([])
        else:
            providers_status[name] = ProviderStatus(status="succeeded", count=len(res))
            succeeded_lists.append(res)

    if len(failures) == len(provider_names):
        raise ServiceUnavailableError(
            message="All academic paper providers failed to return results.",
            code="PAPER_DISCOVERY_FAILED",
            details={"failures": failures},
        )

    ranked_papers = deduplicate_and_rank_papers(succeeded_lists, query=query, limit=limit)
    return DiscoveryResult(
        query=query,
        discovered_count=len(ranked_papers),
        papers=ranked_papers,
        providers=providers_status,
        warnings=warnings,
    )
