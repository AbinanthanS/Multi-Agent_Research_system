"""OpenAlex Works API adapter."""

from __future__ import annotations

import re
from typing import Any

from app.providers.http import ProviderError, fetch_provider_response

OPENALEX_API_URL = "https://api.openalex.org/works"


def _reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str | None:
    if not inverted_index or not isinstance(inverted_index, dict):
        return None
    positioned_words: dict[int, str] = {}
    for word, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int) and pos >= 0:
                positioned_words[pos] = word
    if not positioned_words:
        return None
    text = " ".join(positioned_words[i] for i in sorted(positioned_words.keys())).strip()
    return text or None


def _extract_openalex_id(raw_id: Any) -> str:
    value = str(raw_id or "")
    match = re.search(r"W\d+$", value, re.IGNORECASE)
    return match.group(0) if match else value


def _normalize_doi(doi: Any) -> str | None:
    if not doi:
        return None
    cleaned = re.sub(r"^https?://(dx\.)?doi\.org/", "", str(doi), flags=re.IGNORECASE).strip()
    return cleaned or None


def _normalize_work(work: dict[str, Any]) -> dict[str, Any]:
    location = work.get("primary_location") or {}
    open_access = work.get("open_access") or {}
    raw_year = work.get("publication_year")
    published_year = (
        int(raw_year)
        if isinstance(raw_year, int) and 1900 <= raw_year <= 2100
        else None
    )

    authors: list[str] = []
    for authorship in work.get("authorships") or []:
        if isinstance(authorship, dict):
            author = authorship.get("author") or {}
            name = author.get("display_name")
            if isinstance(name, str) and name.strip():
                authors.append(name.strip())

    raw_title = work.get("display_name") or work.get("title") or ""
    title = re.sub(r"\s+", " ", str(raw_title)).strip()

    return {
        "source": "openalex",
        "source_id": _extract_openalex_id(work.get("id")),
        "doi": _normalize_doi(work.get("doi")),
        "title": title,
        "abstract": _reconstruct_abstract(work.get("abstract_inverted_index")),
        "authors": authors,
        "published_year": published_year,
        "url": location.get("landing_page_url") or (work.get("id") if isinstance(work.get("id"), str) else None),
        "pdf_url": location.get("pdf_url") or open_access.get("oa_url") or None,
        "metadata": {
            "citedByCount": work.get("cited_by_count"),
            "type": work.get("type"),
            "publicationDate": work.get("publication_date"),
        },
    }


async def search_openalex(
    query: str,
    *,
    domain: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Query OpenAlex works API and return normalized paper dicts."""
    search = " ".join(part for part in [query.strip(), (domain or "").strip()] if part)
    params: dict[str, str] = {
        "search": search,
        "per-page": str(min(limit, 50)),
    }
    if year_from is not None or year_to is not None:
        yr_from = year_from if year_from is not None else 1900
        yr_to = year_to if year_to is not None else 2100
        params["filter"] = f"publication_year:{yr_from}-{yr_to}"

    response = await fetch_provider_response(
        OPENALEX_API_URL,
        provider="OpenAlex",
        params=params,
        headers={"Accept": "application/json"},
    )

    try:
        payload = response.json()
    except Exception as exc:
        raise ProviderError("OpenAlex", f"returned invalid JSON: {exc}") from exc

    results_list = payload.get("results")
    if not isinstance(results_list, list):
        raise ProviderError("OpenAlex", "returned an unexpected response structure")

    normalized: list[dict[str, Any]] = []
    for work in results_list:
        if not isinstance(work, dict):
            continue
        paper = _normalize_work(work)
        if paper["source_id"] and paper["title"]:
            normalized.append(paper)
            if len(normalized) >= limit:
                break
    return normalized
