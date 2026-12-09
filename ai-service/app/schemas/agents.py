"""Typed Pydantic I/O and Execution Telemetry Schemas for the 9 Specialist Agents."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

VerificationStatus = Literal[
    "supported",
    "partially_supported",
    "contradicted",
    "insufficient_evidence",
    "unverified",
]

SupportType = Literal["supporting", "contradicting", "contextual"]

ClaimType = Literal["finding", "methodology", "limitation", "implication"]


class DirectorPlan(BaseModel):
    objective_summary: str
    scope_boundaries: str
    max_iterations: int = Field(default=2, ge=1, le=5)
    min_papers_required: int = Field(default=2, ge=1, le=50)
    min_claims_required: int = Field(default=2, ge=1, le=50)
    status_decision: Literal["proceed", "need_more_research", "finalize"] = "proceed"


class PlannerOutput(BaseModel):
    sub_questions: list[str] = Field(..., min_length=1, max_length=6)
    research_dimensions: list[str] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    evidence_requirements: list[str] = Field(default_factory=list)


class DocumentIntelligenceOutput(BaseModel):
    methodologies: list[str] = Field(default_factory=list)
    datasets_and_metrics: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    extraction_failures: list[str] = Field(default_factory=list)


class AtomicClaimItem(BaseModel):
    claim_text: str
    claim_type: ClaimType = "finding"
    is_empirical: bool = True
    hypothesis: str | None = None
    passage_indices: list[int] = Field(default_factory=list)


class ReasoningOutput(BaseModel):
    claims: list[AtomicClaimItem] = Field(default_factory=list)
    hypotheses: list[str] = Field(default_factory=list)


class VerificationItem(BaseModel):
    pair_index: int
    support_type: SupportType
    verification_status: VerificationStatus
    explanation: str


class VerificationOutput(BaseModel):
    assessments: list[VerificationItem] = Field(default_factory=list)
    uncertainty_notes: list[str] = Field(default_factory=list)


class ResearchGapItem(BaseModel):
    gap_type: Literal["methodological", "contradiction", "unaddressed", "retrieval_gap"]
    title: str
    description: str
    is_retrieval_gap: bool = False
    suggested_direction: str | None = None


class GapAnalysisOutput(BaseModel):
    gaps: list[ResearchGapItem] = Field(default_factory=list)
    follow_up_queries: list[str] = Field(default_factory=list)


class ReviewerAssessment(BaseModel):
    quality_passed: bool
    evidence_coverage_score: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_additional_research: bool = False
    review_notes: list[str] = Field(default_factory=list)


class AgentExecutionRecord(BaseModel):
    agent_name: str
    iteration: int = 0
    status: Literal["pending", "running", "completed", "failed", "skipped"] = "completed"
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    duration_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    prompt_name: str | None = None
    prompt_version: str | None = None
    summary: str | None = None
    error: str | None = None


class WorkflowEventRecord(BaseModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    iteration: int = 0
    agent_name: str
    event_type: str  # started | completed | failed | rerouted | cancelled
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
