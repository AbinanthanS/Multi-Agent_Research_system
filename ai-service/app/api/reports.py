"""Report Versioning and Export (Markdown & PDF) API Router."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.errors import NotFoundError
from app.database.session import get_db_session
from app.models.entities import User
from app.repositories.research_repository import ResearchRepository
from app.services.report_export import export_report_markdown, export_report_pdf

router = APIRouter(prefix="/api/v1/reports", tags=["Reports"])


class ReportVersionCreateRequest(BaseModel):
    title: str = Field(..., min_length=2)
    markdown_content: str = Field(..., min_length=10)
    structured_content: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    citation_audit_score: float | None = Field(default=None, ge=0.0, le=1.0)


class ReportExportPayload(BaseModel):
    title: str = Field(..., min_length=2)
    markdown_content: str = Field(..., min_length=1)
    version: int = 1
    citation_audit_score: float | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)


def _serialize_report(report: Any) -> dict[str, Any]:
    return {
        "id": str(report.id),
        "run_id": str(report.run_id),
        "version": report.version,
        "title": report.title,
        "markdown_content": report.markdown_content,
        "structured_content": report.structured_content,
        "citation_audit_score": (
            float(report.citation_audit_score)
            if report.citation_audit_score is not None
            else None
        ),
        "citations": [
            {
                "id": str(c.id),
                "paper_id": str(c.paper_id),
                "passage_id": str(c.passage_id) if c.passage_id else None,
                "citation_index": c.citation_index,
                "inline_tag": c.inline_tag,
                "verified": c.verified,
            }
            for c in (getattr(report, "citations", None) or [])
        ],
        "created_at": report.created_at.isoformat() if report.created_at else "",
    }


@router.get("/runs/{run_id}")
async def list_report_versions(
    run_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """List all persisted report versions for a research run."""
    await ResearchRepository.get_run_for_user(db, run_id, current_user)
    reports = await ResearchRepository.list_report_versions(db, run_id)
    return {"run_id": run_id, "versions": [_serialize_report(r) for r in reports]}


@router.get("/runs/{run_id}/latest")
async def get_latest_report(
    run_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Retrieve the latest report version and citations for a research run."""
    await ResearchRepository.get_run_for_user(db, run_id, current_user)
    reports = await ResearchRepository.list_report_versions(db, run_id)
    if not reports:
        raise NotFoundError(f"No reports found for run '{run_id}'", code="REPORT_NOT_FOUND")
    return _serialize_report(reports[0])


@router.post("/runs/{run_id}/versions", status_code=status.HTTP_201_CREATED)
async def create_report_version(
    run_id: str,
    payload: ReportVersionCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Create a new versioned report for a research run."""
    await ResearchRepository.get_run_for_user(db, run_id, current_user)
    report = await ResearchRepository.save_report_version(
        db,
        run_id=run_id,
        title=payload.title,
        markdown_content=payload.markdown_content,
        structured_content=payload.structured_content,
        citations=payload.citations,
        citation_audit_score=payload.citation_audit_score,
    )
    return _serialize_report(report)


@router.get("/{report_id}/export/markdown")
async def export_persisted_report_markdown(
    report_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Export a persisted report as a downloadable Markdown file."""
    report = await ResearchRepository.get_report_by_id(db, report_id, current_user)
    md_bytes = export_report_markdown(
        title=report.title,
        markdown_content=report.markdown_content,
        version=report.version,
        audit_score=float(report.citation_audit_score) if report.citation_audit_score is not None else None,
    )
    return Response(
        content=md_bytes,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="report-v{report.version}.md"'},
    )


@router.get("/{report_id}/export/pdf")
async def export_persisted_report_pdf(
    report_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Export a persisted report as a downloadable PDF file."""
    report = await ResearchRepository.get_report_by_id(db, report_id, current_user)
    pdf_bytes = export_report_pdf(
        title=report.title,
        markdown_content=report.markdown_content,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="report-v{report.version}.pdf"'},
    )


@router.post("/export/markdown")
async def export_payload_markdown(payload: ReportExportPayload):
    """Export a report payload directly as Markdown."""
    md_bytes = export_report_markdown(
        title=payload.title,
        markdown_content=payload.markdown_content,
        version=payload.version,
        audit_score=payload.citation_audit_score,
    )
    return Response(
        content=md_bytes,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="report-v{payload.version}.md"'},
    )


@router.post("/export/pdf")
async def export_payload_pdf(payload: ReportExportPayload):
    """Export a report payload directly as an academic A4 PDF."""
    pdf_bytes = export_report_pdf(
        title=payload.title,
        markdown_content=payload.markdown_content,
        citations=payload.citations,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="report-v{payload.version}.pdf"'},
    )
