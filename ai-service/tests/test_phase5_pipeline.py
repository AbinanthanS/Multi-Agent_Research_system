"""Unit and integration tests for Phase 5: Providers, SSRF-Safe Ingestion, and Hybrid RAG."""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pymupdf
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.errors import BadRequestError, ServiceUnavailableError
from app.main import app
from app.providers import discovery as discovery_mod
from app.providers.arxiv import search_arxiv
from app.providers.discovery import (
    DiscoveryFilters,
    deduplicate_and_rank_papers,
    discover_papers,
    normalize_doi,
    paper_identity,
)
from app.providers.http import ProviderError
from app.providers.openalex import search_openalex
from app.providers.semantic_scholar import search_semantic_scholar
from app.services.ingestion import ingest_papers
from app.services.pdf_extractor import download_pdf_safely, validate_safe_pdf_url
from app.services.retrieval import (
    RetrievalFilter,
    bm25_search_in_memory,
    dense_search_in_memory,
    reciprocal_rank_fusion,
    rerank_passages,
    retrieve_evidence,
)

SAMPLE_ARXIV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2401.12345v2</id>
    <title>Multi-Agent Scientific Reasoning</title>
    <summary>Agents collaborate to verify claims against academic evidence.</summary>
    <published>2024-03-10T00:00:00Z</published>
    <author><name>Alice Researcher</name></author>
    <category term="cs.AI"/>
    <link rel="alternate" href="https://arxiv.org/abs/2401.12345"/>
    <link title="pdf" type="application/pdf" href="https://arxiv.org/pdf/2401.12345"/>
    <arxiv:doi>10.1000/test.2024</arxiv:doi>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2018.00001v1</id>
    <title>Older Baseline Study</title>
    <summary>Legacy study before cutoff.</summary>
    <published>2018-01-01T00:00:00Z</published>
    <author><name>Bob Legacy</name></author>
  </entry>
</feed>"""


def _make_pdf_bytes(text: str = "Abstract\nMulti-agent retrieval improves evidence accuracy.") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), text, fontsize=12)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


@pytest.mark.asyncio
async def test_arxiv_adapter_normalizes_and_filters_year(monkeypatch):
    """Verify arXiv Atom XML parsing, ID extraction, and year filtering."""
    async def fake_fetch(*args, **kwargs):
        return SimpleNamespace(text=SAMPLE_ARXIV_XML)

    monkeypatch.setattr("app.providers.arxiv.fetch_provider_response", fake_fetch)

    papers = await search_arxiv("multi-agent reasoning", year_from=2020, limit=10)
    assert len(papers) == 1
    p = papers[0]
    assert p["source"] == "arxiv"
    assert p["source_id"] == "2401.12345"
    assert p["doi"] == "10.1000/test.2024"
    assert p["published_year"] == 2024
    assert p["pdf_url"] == "https://arxiv.org/pdf/2401.12345"
    assert p["authors"] == ["Alice Researcher"]


@pytest.mark.asyncio
async def test_arxiv_rejects_doctype_xml(monkeypatch):
    """Ensure unsafe XML DOCTYPE declarations are rejected."""
    unsafe_xml = '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><feed/>'

    async def fake_fetch(*args, **kwargs):
        return SimpleNamespace(text=unsafe_xml)

    monkeypatch.setattr("app.providers.arxiv.fetch_provider_response", fake_fetch)
    with pytest.raises(ProviderError):
        await search_arxiv("test")


@pytest.mark.asyncio
async def test_semantic_scholar_and_openalex_adapters(monkeypatch):
    """Verify Semantic Scholar normalization and OpenAlex abstract reconstruction."""
    s2_payload = {
        "data": [
            {
                "paperId": "s2-123",
                "title": "Evidence Verification in LLMs",
                "abstract": "Automated claim verification reduces hallucinations.",
                "year": 2024,
                "authors": [{"name": "Carol Scientist"}],
                "url": "https://semanticscholar.org/paper/s2-123",
                "externalIds": {"DOI": "10.1234/s2.2024"},
                "openAccessPdf": {"url": "https://example.org/s2.pdf"},
                "citationCount": 42,
            }
        ]
    }
    oa_payload = {
        "results": [
            {
                "id": "https://openalex.org/W987654",
                "doi": "https://doi.org/10.1234/oa.2023",
                "display_name": "Hybrid RAG for Scientific Literature",
                "publication_year": 2023,
                "abstract_inverted_index": {
                    "Hybrid": [0],
                    "retrieval": [1],
                    "combines": [2],
                    "BM25": [3],
                    "and": [4],
                    "dense": [5],
                    "vectors.": [6],
                },
                "authorships": [{"author": {"display_name": "Dave OpenAlex"}}],
                "primary_location": {
                    "landing_page_url": "https://openalex.org/W987654",
                    "pdf_url": "https://example.org/oa.pdf",
                },
                "cited_by_count": 120,
            }
        ]
    }

    monkeypatch.setattr(
        "app.providers.semantic_scholar.fetch_provider_response",
        AsyncMock(return_value=SimpleNamespace(json=lambda: s2_payload)),
    )
    monkeypatch.setattr(
        "app.providers.openalex.fetch_provider_response",
        AsyncMock(return_value=SimpleNamespace(json=lambda: oa_payload)),
    )

    s2_papers = await search_semantic_scholar("claim verification", year_from=2022)
    assert len(s2_papers) == 1
    assert s2_papers[0]["doi"] == "10.1234/s2.2024"
    assert s2_papers[0]["pdf_url"] == "https://example.org/s2.pdf"

    oa_papers = await search_openalex("hybrid retrieval")
    assert len(oa_papers) == 1
    assert oa_papers[0]["source_id"] == "W987654"
    assert oa_papers[0]["doi"] == "10.1234/oa.2023"
    assert oa_papers[0]["abstract"] == "Hybrid retrieval combines BM25 and dense vectors."


def test_deduplication_and_ranking():
    """Verify DOI/title deduplication and PDF enrichment across providers."""
    assert normalize_doi("https://dx.doi.org/10.1000/XYZ") == "10.1000/xyz"
    assert paper_identity({"doi": "https://doi.org/10.1000/ABC", "source": "arxiv", "source_id": "1"}) == "doi:10.1000/abc"

    list_a = [
        {
            "source": "arxiv",
            "source_id": "2401.1",
            "doi": "10.1000/dup",
            "title": "Hybrid RAG Benchmarking",
            "abstract": "Hybrid retrieval improves recall.",
            "authors": ["A"],
            "published_year": 2024,
            "pdf_url": None,
            "metadata": {"citationCount": 10},
        }
    ]
    list_b = [
        {
            "source": "semantic_scholar",
            "source_id": "s2-1",
            "doi": "https://doi.org/10.1000/DUP",
            "title": "Hybrid RAG Benchmarking!",
            "abstract": "Hybrid retrieval improves recall.",
            "authors": ["A"],
            "published_year": 2024,
            "pdf_url": "https://example.org/paper.pdf",
            "metadata": {"citationCount": 250},
        },
        {
            "source": "openalex",
            "source_id": "W2",
            "doi": None,
            "title": "Hybrid RAG Benchmarking",  # same normalized title, no DOI
            "pdf_url": "https://example.org/oa.pdf",
            "metadata": {},
        },
    ]

    merged = deduplicate_and_rank_papers([list_a, list_b], query="Hybrid RAG", limit=10)
    assert len(merged) == 1
    assert merged[0].doi == "10.1000/dup"
    # Enriched PDF URL from the duplicate OpenAlex record
    assert merged[0].pdf_url == "https://example.org/oa.pdf"


@pytest.mark.asyncio
async def test_discover_papers_partial_and_total_failures(monkeypatch):
    """Succeed if >=1 provider succeeds; raise ServiceUnavailableError if all fail."""
    monkeypatch.setattr(
        discovery_mod,
        "search_arxiv",
        AsyncMock(return_value=[{"source": "arxiv", "source_id": "1", "title": "Paper One", "metadata": {}}]),
    )
    monkeypatch.setattr(
        discovery_mod,
        "search_semantic_scholar",
        AsyncMock(side_effect=ProviderError("Semantic Scholar", "HTTP 503")),
    )
    monkeypatch.setattr(
        discovery_mod,
        "search_openalex",
        AsyncMock(return_value=[]),
    )

    res = await discover_papers("Paper One", DiscoveryFilters(max_papers=5))
    assert res.discovered_count == 1
    assert res.providers["arxiv"].status == "succeeded"
    assert res.providers["semantic_scholar"].status == "failed"
    assert len(res.warnings) == 1

    # Now fail all 3
    monkeypatch.setattr(discovery_mod, "search_arxiv", AsyncMock(side_effect=ProviderError("arXiv", "503")))
    monkeypatch.setattr(discovery_mod, "search_openalex", AsyncMock(side_effect=ProviderError("OpenAlex", "503")))
    with pytest.raises(ServiceUnavailableError):
        await discover_papers("Paper One")


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://arxiv.org/pdf/sample.pdf",
        "http://127.0.0.1/secret.pdf",
        "http://localhost:8000/internal.pdf",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/private.pdf",
        "http://192.168.1.1/router.pdf",
        "http://metadata.google.internal/computeMetadata/v1/",
    ],
)
def test_ssrf_blocks_unsafe_urls(bad_url):
    """Ensure SSRF validation blocks private, loopback, metadata, and non-HTTP URLs."""
    with pytest.raises(BadRequestError):
        validate_safe_pdf_url(bad_url)


@pytest.mark.asyncio
async def test_download_pdf_safely_validates_mime_and_magic_header(monkeypatch):
    """Reject HTML payloads or wrong MIME types even if HTTP 200."""
    class FakeResp:
        def __init__(self, headers, chunks):
            self.status_code = 200
            self.headers = headers
            self._chunks = chunks

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def aiter_bytes(self, chunk_size=65536):
            for c in self._chunks:
                yield c

    class FakeClient:
        def __init__(self, resp):
            self._resp = resp

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def stream(self, method, url, **kwargs):
            return self._resp

    # HTML MIME should fail
    monkeypatch.setattr(
        "httpx.AsyncClient",
        lambda *a, **kw: FakeClient(FakeResp({"content-type": "text/html"}, [b"<html></html>"])),
    )
    with pytest.raises(BadRequestError) as exc1:
        await download_pdf_safely("https://arxiv.org/pdf/2401.12345")
    assert exc1.value.code == "INVALID_PDF_MIME"

    # PDF MIME but non-%PDF- bytes should fail
    monkeypatch.setattr(
        "httpx.AsyncClient",
        lambda *a, **kw: FakeClient(FakeResp({"content-type": "application/pdf"}, [b"NOT_A_PDF"])),
    )
    with pytest.raises(BadRequestError) as exc2:
        await download_pdf_safely("https://arxiv.org/pdf/2401.12345")
    assert exc2.value.code == "INVALID_PDF_SIGNATURE"

    # Valid PDF bytes succeed
    valid_pdf = _make_pdf_bytes()
    monkeypatch.setattr(
        "httpx.AsyncClient",
        lambda *a, **kw: FakeClient(FakeResp({"content-type": "application/pdf"}, [valid_pdf])),
    )
    downloaded = await download_pdf_safely("https://arxiv.org/pdf/2401.12345")
    assert downloaded.startswith(b"%PDF-")


@pytest.mark.asyncio
async def test_ingest_papers_and_hybrid_retrieval(monkeypatch):
    """Verify end-to-end paper ingestion, embedding provenance, and 4 retrieval modes."""
    sample_pdf = _make_pdf_bytes(
        "Abstract\nReciprocal rank fusion combines sparse BM25 and dense pgvector scores.\n\n"
        "Results\nHybrid retrieval outperformed single-stage BM25 by 18% Recall@5."
    )
    monkeypatch.setattr(
        "app.services.ingestion.download_pdf_safely",
        AsyncMock(return_value=sample_pdf),
    )
    monkeypatch.setattr("app.services.ingestion.embedding_service._is_available", lambda: True)
    monkeypatch.setattr(
        "app.services.ingestion.embedding_service.embed_many",
        AsyncMock(side_effect=lambda texts, **kw: [[1.0, 0.0, 0.0] + [0.0] * 765 for _ in texts]),
    )
    monkeypatch.setattr(
        "app.services.retrieval.embedding_service.embed_query",
        AsyncMock(return_value=[1.0, 0.0, 0.0] + [0.0] * 765),
    )

    papers = [
        {
            "source": "arxiv",
            "source_id": "2401.99999",
            "doi": "10.1000/rag.2024",
            "title": "Hybrid RAG Evaluation",
            "abstract": "We study hybrid retrieval with reciprocal rank fusion.",
            "authors": ["Alice"],
            "published_year": 2024,
            "pdf_url": "https://arxiv.org/pdf/2401.99999",
        },
        # Duplicate paper should be skipped
        {
            "source": "semantic_scholar",
            "source_id": "s2-dup",
            "doi": "10.1000/rag.2024",
            "title": "Hybrid RAG Evaluation",
            "abstract": "Duplicate",
            "published_year": 2024,
        },
    ]

    ingested = await ingest_papers(papers, run_id="run-p5", generate_embeddings=True)
    assert ingested.papers_processed == 1
    assert len(ingested.passages) >= 2
    assert ingested.statuses[0].pdf_extracted is True
    assert ingested.passages[0]["metadata"]["embedding_model"] is not None
    assert ingested.passages[0]["metadata"]["embedding_dimensions"] == 768

    # Test all 4 retrieval modes
    for mode in ("bm25", "dense", "hybrid", "hybrid_rerank"):
        hits = await retrieve_evidence(
            "reciprocal rank fusion hybrid retrieval",
            passages=ingested.passages,
            mode=mode,
            top_k=5,
        )
        assert len(hits) >= 1
        assert hits[0].retrieval_mode == mode

    # Test metadata year filter excludes 2024 paper when max year is 2020
    filtered_hits = await retrieve_evidence(
        "reciprocal rank fusion",
        passages=ingested.passages,
        mode="bm25",
        filters=RetrievalFilter(year_to=2020),
    )
    assert filtered_hits == []


def test_rrf_and_reranker_ordering():
    """Verify RRF boosts items appearing strongly in both dense and sparse lists."""
    dense = bm25_search_in_memory(
        "quantum error correction",
        [
            {"id": "p1", "text": "quantum error correction surface code", "section": "Results"},
            {"id": "p2", "text": "quantum entanglement basics", "section": "References"},
        ],
    )
    sparse = dense_search_in_memory(
        [1.0, 0.0],
        [
            {"id": "p1", "text": "quantum error correction surface code", "section": "Results", "embedding": [0.9, 0.1]},
            {"id": "p2", "text": "quantum entanglement basics", "section": "References", "embedding": [0.2, 0.9]},
        ],
    )
    fused = reciprocal_rank_fusion(dense, sparse)
    assert fused[0].id == "p1"
    reranked = rerank_passages("quantum error correction", fused, top_k=2)
    assert reranked[0].id == "p1"
    assert reranked[0].rerank_score is not None


@pytest.mark.asyncio
async def test_papers_api_endpoints(monkeypatch):
    """Verify /api/v1/papers/discover, /ingest, and /search endpoints end-to-end."""
    monkeypatch.setattr(
        "app.api.papers.discover_papers",
        AsyncMock(
            return_value={
                "query": "transformers",
                "discovered_count": 1,
                "papers": [
                    {
                        "source": "arxiv",
                        "source_id": "1706.03762",
                        "doi": None,
                        "title": "Attention Is All You Need",
                        "abstract": "Self-attention replaces recurrence.",
                        "authors": ["Vaswani et al."],
                        "published_year": 2017,
                        "url": "https://arxiv.org/abs/1706.03762",
                        "pdf_url": None,
                        "relevance_score": 0.92,
                        "metadata": {},
                    }
                ],
                "providers": {"arxiv": {"status": "succeeded", "count": 1}},
                "warnings": [],
            }
        ),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        disc_resp = await client.post("/api/v1/papers/discover", json={"query": "transformers"})
        assert disc_resp.status_code == 200
        assert disc_resp.json()["discovered_count"] == 1

        ingest_resp = await client.post(
            "/api/v1/papers/ingest",
            json={
                "papers": disc_resp.json()["papers"],
                "max_pdf_papers": 0,
                "generate_embeddings": False,
            },
        )
        assert ingest_resp.status_code == 200
        passages = ingest_resp.json()["passages"]
        assert len(passages) >= 1

        search_resp = await client.post(
            "/api/v1/papers/search",
            json={
                "query": "self-attention recurrence",
                "passages": passages,
                "mode": "bm25",
                "top_k": 3,
            },
        )
        assert search_resp.status_code == 200
        assert search_resp.json()["count"] >= 1
