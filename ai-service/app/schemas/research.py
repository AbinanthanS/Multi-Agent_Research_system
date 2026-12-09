"""Pydantic schemas for the research execution endpoint."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class PaperInput(BaseModel):
    id: str
    title: str
    abstract: str | None = None
    authors: list[str] | None = None
    published_year: int | None = None
    url: str | None = None
    pdf_url: str | None = None


class ResearchExecuteRequest(BaseModel):
    run_id: str = Field(..., description="UUID of the research run")
    question: str = Field(..., min_length=3, description="Research question or prompt")
    papers: list[PaperInput] = Field(
        default_factory=list, description="Candidate papers to extract and synthesize"
    )
    filters: dict[str, Any] = Field(default_factory=dict)
    max_iterations: int = Field(default=2, ge=1, le=5)
    max_papers: int = Field(default=15, ge=1, le=100)
    max_documents: int = Field(default=5, ge=1, le=25)
    enable_iterative_discovery: bool = False
    strict_llm: bool = False


class PassageOutput(BaseModel):
    id: str
    paper_id: str
    passage_index: int
    text: str
    page_number: int | None = None
    section: str = "General"
    embedding: list[float] | None = None


class ClaimOutput(BaseModel):
    id: str
    claim_text: str
    claim_type: str
    verification_status: str = "unverified"
    confidence: float


class ClaimEvidenceOutput(BaseModel):
    claim_id: str
    passage_id: str
    support_type: str
    explanation: str


class ResearchGapOutput(BaseModel):
    gap_type: str
    title: str
    description: str
    is_retrieval_gap: bool = False
    suggested_direction: str | None = None


class ReportOutput(BaseModel):
    title: str
    markdown_content: str
    structured_content: dict[str, Any]


class ResearchExecuteResponse(BaseModel):
    run_id: str
    status: str = "completed"
    passages: list[PassageOutput]
    claims: list[ClaimOutput]
    evidence: list[ClaimEvidenceOutput]
    gaps: list[ResearchGapOutput] = Field(default_factory=list)
    agent_executions: list[dict[str, Any]] = Field(default_factory=list)
    workflow_events: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    report: ReportOutput
