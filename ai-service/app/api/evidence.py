"""Claims, Evidence Provenance, Contradictions, and Citation Audit API Router."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.database.session import get_db_session
from app.models.entities import User
from app.repositories.research_repository import ResearchRepository
from app.services.citation_audit import (
    CitationAuditResult,
    audit_citations_and_provenance,
)

router = APIRouter(prefix="/api/v1/evidence", tags=["Evidence & Provenance"])


class CitationAuditRequest(BaseModel):
    papers: list[dict[str, Any]] = Field(default_factory=list)
    passages: list[dict[str, Any]] = Field(default_factory=list)
    claims: list[dict[str, Any]] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)


@router.get("/runs/{run_id}/claims")
async def get_run_claims(
    run_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Retrieve persisted claims with supporting, contradicting, and contextual passage provenance."""
    await ResearchRepository.get_run_for_user(db, run_id, current_user)
    claims = await ResearchRepository.get_claims_with_evidence(db, run_id)
    return {"run_id": run_id, "count": len(claims), "claims": claims}


@router.get("/runs/{run_id}/contradictions")
async def get_run_contradictions(
    run_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Retrieve contradicted claims and conflicting passage evidence for a research run."""
    await ResearchRepository.get_run_for_user(db, run_id, current_user)
    all_claims = await ResearchRepository.get_claims_with_evidence(db, run_id)
    contradictions = [
        c
        for c in all_claims
        if c["verification_status"] == "contradicted" or len(c["contradicting_evidence"]) > 0
    ]
    return {"run_id": run_id, "count": len(contradictions), "contradictions": contradictions}


@router.get("/runs/{run_id}/gaps")
async def get_run_gaps(
    run_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Retrieve identified research gaps for a research run."""
    await ResearchRepository.get_run_for_user(db, run_id, current_user)
    gaps = await ResearchRepository.get_gaps(db, run_id)
    return {
        "run_id": run_id,
        "count": len(gaps),
        "gaps": [
            {
                "id": str(g.id),
                "gap_type": g.gap_type,
                "title": g.title,
                "description": g.description,
                "suggested_direction": g.suggested_direction,
            }
            for g in gaps
        ],
    }


@router.post("/audit", response_model=CitationAuditResult)
async def run_citation_audit(payload: CitationAuditRequest) -> CitationAuditResult:
    """Perform 7-point citation provenance verification across papers, passages, and claims."""
    return audit_citations_and_provenance(
        papers=payload.papers,
        passages=payload.passages,
        claims=payload.claims,
        evidence=payload.evidence,
        citations=payload.citations,
    )
