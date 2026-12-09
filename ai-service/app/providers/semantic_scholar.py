"""Semantic Scholar Graph API adapter."""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.providers.http import ProviderError, fetch_provider_response

SEMANTIC_SCHOLAR_API_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
_FIELDS = [
    "title",
    "abstract",
    "year",
    "authors",
    "url",
    "externalIds",
    "openAccessPdf",
    "publicationDate",
    "venue",
    "fieldsOfStudy",
    "citationCount",
]


def _build_year_filter(year_from: int | None, year_to: int | None) -> str | None:
    if year_from is not None and year_to is not None:
        return f"{year_from}-{year_to}"
    if year_from is not None:
        return f"{year_from}-"
    if year_to is not None:
        return f"-{year_to}"
    return None


def _normalize_paper(paper: dict[str, Any]) -> dict[str, Any]:
    raw_year = paper.get("year")
    published_year = (
        int(raw_year)
        if isinstance(raw_year, int) and 1900 <= raw_year <= 2100
        else None
    )
    external_ids = paper.get("externalIds") or {}
    open_access = paper.get("openAccessPdf") or {}
    authors = [
        a["name"]
        for a in (paper.get("authors") or [])
        if isinstance(a, dict) and a.get("name")
    ]

    return {
        "source": "semantic_scholar",
        "source_id": paper.get("paperId"),
        "doi": external_ids.get("DOI"),
        "title": str(paper.get("title") or "").strip(),
        "abstract": paper.get("abstract") or None,
        "authors": authors,
        "published_year": published_year,
        "url": paper.get("url") or None,
        "pdf_url": open_access.get("url") or None,
        "metadata": {
            "publicationDate": paper.get("publicationDate"),
            "venue": paper.get("venue"),
            "fieldsOfStudy": paper.get("fieldsOfStudy") or [],
            "citationCount": paper.get("citationCount"),
        },
    }


async def search_semantic_scholar(
    query: str,
    *,
    domain: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Query Semantic Scholar paper search API and normalize results."""
    settings = get_settings()
    search_query = f"{query} {domain}".strip() if domain else query.strip()

    params: dict[str, str] = {
        "query": search_query,
        "limit": str(min(limit, 100)),
        "fields": ",".join(_FIELDS),
    }
    year_filter = _build_year_filter(year_from, year_to)
    if year_filter:
        params["year"] = year_filter

    headers = {"Accept": "application/json"}
    if settings.SEMANTIC_SCHOLAR_API_KEY:
        headers["x-api-key"] = settings.SEMANTIC_SCHOLAR_API_KEY

    response = await fetch_provider_response(
        SEMANTIC_SCHOLAR_API_URL,
        provider="Semantic Scholar",
        params=params,
        headers=headers,
    )

    try:
        payload = response.json()
    except Exception as exc:
        raise ProviderError("Semantic Scholar", f"returned invalid JSON: {exc}") from exc

    data = payload.get("data")
    if not isinstance(data, list):
        raise ProviderError("Semantic Scholar", "returned an unexpected response structure")

    results: list[dict[str, Any]] = []
    for raw in data:
        if (
            isinstance(raw, dict)
            and isinstance(raw.get("paperId"), str)
            and isinstance(raw.get("title"), str)
            and raw["title"].strip()
        ):
            results.append(_normalize_paper(raw))
    return results[:limit]
