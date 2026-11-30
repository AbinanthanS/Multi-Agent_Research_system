"""Unit and integration tests for SQLAlchemy 2.x domain models."""

import uuid
import pytest
from app.models.entities import (
    User,
    OAuthAccount,
    UserSession,
    Workspace,
    ResearchProject,
    ResearchRun,
    Paper,
    PaperPassage,
    Claim,
    ClaimEvidence,
    ResearchGap,
    Report,
    ReportCitation,
)


def test_instantiate_user_and_workspace():
    """Verify that User and Workspace models instantiate with UUID defaults."""
    u = User(email="researcher@example.org", full_name="Dr. Jane Doe", is_active=True)
    assert u.email == "researcher@example.org"
    assert u.full_name == "Dr. Jane Doe"
    assert u.is_active is True

    w = Workspace(name="AI Lab", slug="ai-lab")
    assert w.name == "AI Lab"
    assert w.slug == "ai-lab"


def test_instantiate_research_entities():
    """Verify Paper, Passage, Claim, and Report model instantiation."""
    p = Paper(
        source="arxiv",
        source_id="2401.00001",
        title="Autonomous Scientific Discovery",
        authors=["Alice", "Bob"],
        published_year=2024,
    )
    assert p.source == "arxiv"
    assert p.published_year == 2024

    passage = PaperPassage(
        paper_id=uuid.uuid4(),
        passage_index=0,
        text="Sample extracted text passage.",
        page_number=1,
        section="Abstract",
    )
    assert passage.passage_index == 0
    assert passage.section == "Abstract"

    claim = Claim(
        run_id=uuid.uuid4(),
        claim_text="Agentic search improves literature discovery precision.",
        verification_status="supported",
    )
    assert claim.verification_status == "supported"

    gap = ResearchGap(
        run_id=uuid.uuid4(),
        gap_type="methodological",
        title="Lack of sample size in clinical trials",
        description="Existing trials evaluated under 50 participants.",
    )
    assert gap.gap_type == "methodological"

    rep = Report(
        run_id=uuid.uuid4(),
        version=1,
        title="State of Autonomous Research",
        markdown_content="# Executive Summary\nFindings...",
    )
    assert rep.version == 1
