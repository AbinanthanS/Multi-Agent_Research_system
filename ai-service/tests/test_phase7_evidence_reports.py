"""Unit and integration tests for Phase 7: Evidence Provenance, Citation Audit, Versioning, & Exports."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pymupdf
import pytest
from httpx import ASGITransport, AsyncClient

from app.api.auth import get_current_user
from app.core.errors import ForbiddenError
from app.database.session import get_db_session
from app.main import app
from app.models.entities import ResearchRun, User
from app.repositories.research_repository import ResearchRepository
from app.services.citation_audit import audit_citations_and_provenance
from app.services.report_export import export_report_markdown, export_report_pdf


def test_citation_audit_verifies_real_and_rejects_fabricated_citations():
    """Verify 7-point provenance audit accepts valid citations and flags fabricated ones."""
    papers = [
        {
            "id": "paper-real",
            "title": "Self-Attention Mechanisms in Scientific Discovery",
            "doi": "10.1000/real.2024",
            "url": "https://arxiv.org/abs/2401.00001",
        },
        {
            "id": "paper-fake-meta",
            "title": "Placeholder",
            "doi": None,
            "url": None,
        },
    ]
    passages = [
        {
            "id": "ps-real",
            "paper_id": "paper-real",
            "text": "Self-attention improved scientific claim extraction accuracy by 15%.",
            "page_number": 3,
            "section": "Results",
        },
        {
            "id": "ps-bad-page",
            "paper_id": "paper-real",
            "text": "Random unrelated sentence without claim link.",
            "page_number": 0,
            "section": "Body",
        },
    ]
    claims = [
        {
            "id": "cl-1",
            "claim_text": "Self-attention improved claim extraction accuracy.",
            "verification_status": "supported",
        },
        {
            "id": "cl-2",
            "claim_text": "Unsupported speculation without passage.",
            "verification_status": "insufficient_evidence",
        },
        {
            "id": "cl-3",
            "claim_text": "Contradicted hypothesis.",
            "verification_status": "contradicted",
        },
    ]
    evidence = [
        {
            "claim_id": "cl-1",
            "passage_id": "ps-real",
            "support_type": "supporting",
        }
    ]
    citations = [
        {
            "citation_index": 1,
            "inline_tag": "[1]",
            "paper_id": "paper-real",
            "passage_id": "ps-real",
        },
        {
            "citation_index": 2,
            "inline_tag": "[2]",
            "paper_id": "paper-nonexistent",
            "passage_id": "ps-missing",
        },
        {
            "citation_index": 3,
            "inline_tag": "[3]",
            "paper_id": "paper-fake-meta",
            "passage_id": "ps-bad-page",
        },
    ]

    audit = audit_citations_and_provenance(
        papers=papers,
        passages=passages,
        claims=claims,
        evidence=evidence,
        citations=citations,
    )

    assert audit.total_citations == 3
    assert audit.verified_citations == 1
    assert audit.unverified_citations == 2
    assert audit.items[0].verified is True
    assert audit.items[1].verified is False
    assert audit.items[2].verified is False
    assert "cl-2" in audit.unsupported_claim_ids
    assert "cl-3" in audit.contradicted_claim_ids
    assert pytest.approx(audit.audit_score, abs=1e-4) == round(1 / 3, 4)


def test_markdown_and_pdf_report_exports():
    """Verify Markdown export and PyMuPDF multi-page academic PDF rendering."""
    md_text = (
        "# ResearchOS Synthesis Report\n\n"
        "## 1. Executive Summary\n"
        "Empirical evaluation shows **hybrid RAG** improves recall.\n\n"
        "## 2. Comparative Table\n"
        "| Claim | Status |\n"
        "| :--- | :--- |\n"
        "| Hybrid RAG outperforms BM25 | supported |\n\n"
        "> Quoted passage evidence from Page 2.\n\n"
        "- Bullet point insight with `inline_code`\n"
    )

    md_bytes = export_report_markdown(
        title="ResearchOS Synthesis Report",
        markdown_content=md_text,
        version=2,
        audit_score=0.95,
    )
    decoded = md_bytes.decode("utf-8")
    assert "Version: v2" in decoded
    assert "Citation Audit Score: 0.95" in decoded
    assert "hybrid RAG" in decoded

    pdf_bytes = export_report_pdf(
        title="ResearchOS Synthesis Report",
        markdown_content=md_text,
    )
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 1000

    # Parse generated PDF with PyMuPDF to verify readable text
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    assert len(doc) >= 1
    extracted = "\n".join(page.get_text() for page in doc)
    doc.close()
    assert "ResearchOS Synthesis Report" in extracted
    assert "Executive Summary" in extracted


@pytest.mark.asyncio
async def test_repository_enforces_user_ownership():
    """Verify get_run_for_user raises ForbiddenError when another user accesses a run."""
    owner_id = uuid.uuid4()
    other_user = User(
        id=uuid.uuid4(),
        email="intruder@example.org",
        is_active=True,
        is_superuser=False,
    )
    run_id = uuid.uuid4()
    mock_run = ResearchRun(
        id=run_id,
        owner_id=owner_id,
        question="Private question",
        status="completed",
        filters={},
    )

    mock_db = AsyncMock()
    mock_db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: mock_run)

    with pytest.raises(ForbiddenError):
        await ResearchRepository.get_run_for_user(mock_db, run_id, other_user)


@pytest.mark.asyncio
async def test_evidence_and_report_api_endpoints(monkeypatch):
    """Verify /api/v1/evidence/* and /api/v1/reports/* HTTP contracts end-to-end."""
    fake_user = User(
        id=uuid.uuid4(),
        email="alice@researchos.org",
        full_name="Dr. Alice",
        is_active=True,
        is_superuser=False,
    )
    fake_run_id = str(uuid.uuid4())
    fake_report_id = str(uuid.uuid4())

    fake_report = SimpleNamespace(
        id=uuid.UUID(fake_report_id),
        run_id=uuid.UUID(fake_run_id),
        version=1,
        title="Sample Report",
        markdown_content="# Sample Report\n\n## 1. Executive Summary\nVerified findings.",
        structured_content={"claims_count": 1},
        citation_audit_score=1.0,
        citations=[],
        created_at=datetime.now(UTC),
    )

    monkeypatch.setattr(
        ResearchRepository,
        "get_run_for_user",
        AsyncMock(return_value=SimpleNamespace(id=uuid.UUID(fake_run_id), owner_id=fake_user.id)),
    )
    monkeypatch.setattr(
        ResearchRepository,
        "get_claims_with_evidence",
        AsyncMock(
            return_value=[
                {
                    "id": str(uuid.uuid4()),
                    "run_id": fake_run_id,
                    "claim_text": "Conflicting empirical finding.",
                    "claim_type": "finding",
                    "verification_status": "contradicted",
                    "confidence": 0.85,
                    "supporting_evidence": [],
                    "contradicting_evidence": [{"passage_id": "p1", "explanation": "Refutes"}],
                    "contextual_evidence": [],
                }
            ]
        ),
    )
    monkeypatch.setattr(
        ResearchRepository,
        "list_report_versions",
        AsyncMock(return_value=[fake_report]),
    )
    monkeypatch.setattr(
        ResearchRepository,
        "get_report_by_id",
        AsyncMock(return_value=fake_report),
    )

    async def _fake_db():
        yield AsyncMock()

    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_db_session] = _fake_db

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Claims & Contradictions
            claims_resp = await client.get(f"/api/v1/evidence/runs/{fake_run_id}/claims")
            assert claims_resp.status_code == 200
            assert claims_resp.json()["count"] == 1

            contra_resp = await client.get(f"/api/v1/evidence/runs/{fake_run_id}/contradictions")
            assert contra_resp.status_code == 200
            assert contra_resp.json()["count"] == 1

            # 2. Stateless Citation Audit
            audit_resp = await client.post(
                "/api/v1/evidence/audit",
                json={
                    "papers": [{"id": "p1", "title": "Paper Title", "doi": "10.1000/1"}],
                    "passages": [{"id": "ps1", "paper_id": "p1", "text": "Evidence text match", "page_number": 1}],
                    "claims": [{"id": "c1", "claim_text": "Evidence text claim", "verification_status": "supported"}],
                    "evidence": [{"claim_id": "c1", "passage_id": "ps1", "support_type": "supporting"}],
                    "citations": [{"citation_index": 1, "inline_tag": "[1]", "paper_id": "p1", "passage_id": "ps1"}],
                },
            )
            assert audit_resp.status_code == 200
            assert audit_resp.json()["verified_citations"] == 1

            # 3. Report versions & persisted exports
            versions_resp = await client.get(f"/api/v1/reports/runs/{fake_run_id}")
            assert versions_resp.status_code == 200
            assert versions_resp.json()["versions"][0]["version"] == 1

            md_resp = await client.get(f"/api/v1/reports/{fake_report_id}/export/markdown")
            assert md_resp.status_code == 200
            assert "text/markdown" in md_resp.headers["content-type"]

            pdf_resp = await client.get(f"/api/v1/reports/{fake_report_id}/export/pdf")
            assert pdf_resp.status_code == 200
            assert pdf_resp.headers["content-type"] == "application/pdf"
            assert pdf_resp.content.startswith(b"%PDF-")

            # 4. Direct payload PDF export
            direct_pdf = await client.post(
                "/api/v1/reports/export/pdf",
                json={
                    "title": "Direct Export",
                    "markdown_content": "# Direct Export\n\nBody text.",
                },
            )
            assert direct_pdf.status_code == 200
            assert direct_pdf.content.startswith(b"%PDF-")
    finally:
        app.dependency_overrides.clear()
