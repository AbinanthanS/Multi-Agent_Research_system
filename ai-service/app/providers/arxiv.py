"""arXiv Atom XML API adapter for academic literature discovery."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from app.providers.http import ProviderError, fetch_provider_response

ARXIV_API_URL = "https://export.arxiv.org/api/query"
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _extract_arxiv_id(raw_id: str) -> str:
    match = re.search(r"/abs/(.+)$", raw_id)
    if not match:
        return raw_id.strip()
    return re.sub(r"v\d+$", "", match.group(1).strip())


def _normalize_entry(entry: ET.Element) -> dict[str, Any] | None:
    id_el = entry.find("atom:id", _ATOM_NS)
    raw_id = (id_el.text or "").strip() if id_el is not None else ""
    source_id = _extract_arxiv_id(raw_id)

    title_el = entry.find("atom:title", _ATOM_NS)
    title = re.sub(r"\s+", " ", (title_el.text or "")).strip() if title_el is not None else ""
    if not source_id or not title:
        return None

    summary_el = entry.find("atom:summary", _ATOM_NS)
    abstract = (summary_el.text or "").strip() if summary_el is not None else ""

    published_el = entry.find("atom:published", _ATOM_NS)
    published_str = (published_el.text or "").strip() if published_el is not None else ""
    year_match = re.match(r"^(\d{4})-", published_str)
    published_year = int(year_match.group(1)) if year_match else None

    updated_el = entry.find("atom:updated", _ATOM_NS)
    updated_str = (updated_el.text or "").strip() if updated_el is not None else None

    authors: list[str] = []
    for author_el in entry.findall("atom:author", _ATOM_NS):
        name_el = author_el.find("atom:name", _ATOM_NS)
        if name_el is not None and name_el.text and name_el.text.strip():
            authors.append(name_el.text.strip())

    categories: list[str] = []
    for cat_el in entry.findall("atom:category", _ATOM_NS):
        term = cat_el.attrib.get("term")
        if term:
            categories.append(term)

    pdf_url: str | None = None
    abstract_url: str | None = None
    for link_el in entry.findall("atom:link", _ATOM_NS):
        rel = link_el.attrib.get("rel")
        ltitle = link_el.attrib.get("title")
        ltype = link_el.attrib.get("type")
        href = link_el.attrib.get("href")
        if not href:
            continue
        if ltitle == "pdf" or ltype == "application/pdf":
            pdf_url = href
        elif rel == "alternate":
            abstract_url = href

    doi_el = entry.find("arxiv:doi", _ATOM_NS)
    doi = (doi_el.text or "").strip() if doi_el is not None and doi_el.text else None

    return {
        "source": "arxiv",
        "source_id": source_id,
        "doi": doi,
        "title": title,
        "abstract": abstract or None,
        "authors": authors,
        "published_year": published_year,
        "url": abstract_url or raw_id,
        "pdf_url": pdf_url,
        "metadata": {
            "categories": categories,
            "published": published_str or None,
            "updated": updated_str,
        },
    }


async def search_arxiv(
    query: str,
    *,
    domain: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Query arXiv Atom feed and return normalized paper dicts."""
    search_terms = f"{query} {domain}".strip() if domain else query.strip()
    params = {
        "search_query": f"all:{search_terms}",
        "start": "0",
        "max_results": str(min(limit * 3, 100)),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }

    response = await fetch_provider_response(
        ARXIV_API_URL,
        provider="arXiv",
        params=params,
        headers={"Accept": "application/atom+xml, application/xml"},
    )

    xml_text = response.text
    # Guard against XML entity expansion / DOCTYPE injection
    if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        raise ProviderError("arXiv", "returned unsafe XML with DOCTYPE/ENTITY declarations")

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ProviderError("arXiv", f"returned invalid XML: {exc}") from exc

    results: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", _ATOM_NS):
        paper = _normalize_entry(entry)
        if not paper:
            continue
        pub_year = paper.get("published_year")
        if year_from is not None and (pub_year is None or pub_year < year_from):
            continue
        if year_to is not None and (pub_year is None or pub_year > year_to):
            continue
        results.append(paper)
        if len(results) >= limit:
            break
    return results
