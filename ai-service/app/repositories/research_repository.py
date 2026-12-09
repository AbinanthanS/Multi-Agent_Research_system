"""SQLAlchemy 2.x Asynchronous Repository for Research Projects, Evidence, and Reports.

Provides strict user/workspace ownership checks, atomic persistence of claims,
evidence links, research gaps, report versions, and verified citations.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import ForbiddenError, NotFoundError
from app.models.entities import (
    Claim,
    ClaimEvidence,
    Paper,
    PaperPassage,
    Report,
    ReportCitation,
    ResearchGap,
    ResearchProject,
    ResearchRun,
    ResearchRunPaper,
    User,
    Workspace,
    WorkspaceMember,
)
from app.services.citation_audit import audit_citations_and_provenance


def _to_uuid(val: str | uuid.UUID) -> uuid.UUID:
    return val if isinstance(val, uuid.UUID) else uuid.UUID(str(val))


class ResearchRepository:
    """Data-access layer enforcing multi-tenant ownership and provenance integrity."""

    @staticmethod
    async def ensure_personal_workspace(db: AsyncSession, user: User) -> Workspace:
        """Return the user's personal workspace, creating one if absent."""
        stmt = (
            select(Workspace)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(WorkspaceMember.user_id == user.id)
            .order_by(Workspace.created_at)
            .limit(1)
        )
        res = await db.execute(stmt)
        ws = res.scalar_one_or_none()
        if ws is not None:
            return ws

        slug = f"ws-{str(user.id)[:8]}"
        ws = Workspace(
            name=f"{user.full_name or user.email.split('@')[0]}'s Workspace",
            slug=slug,
            description="Personal ResearchOS workspace",
        )
        db.add(ws)
        await db.flush()
        db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role="owner"))
        await db.flush()
        return ws

    @staticmethod
    async def create_project(
        db: AsyncSession,
        user: User,
        *,
        title: str,
        description: str | None = None,
        workspace_id: uuid.UUID | None = None,
    ) -> ResearchProject:
        if workspace_id is None:
            ws = await ResearchRepository.ensure_personal_workspace(db, user)
            workspace_id = ws.id
        else:
            mem = await db.execute(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id == user.id,
                )
            )
            if mem.scalar_one_or_none() is None:
                raise ForbiddenError("You do not have access to this workspace.")

        project = ResearchProject(
            workspace_id=workspace_id,
            title=title.strip(),
            description=description,
        )
        db.add(project)
        await db.flush()
        return project

    @staticmethod
    async def list_projects(db: AsyncSession, user: User) -> list[ResearchProject]:
        stmt = (
            select(ResearchProject)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == ResearchProject.workspace_id)
            .where(WorkspaceMember.user_id == user.id)
            .order_by(desc(ResearchProject.created_at))
        )
        res = await db.execute(stmt)
        return list(res.scalars().all())

    @staticmethod
    async def create_run(
        db: AsyncSession,
        user: User,
        *,
        question: str,
        project_id: uuid.UUID | None = None,
        filters: dict[str, Any] | None = None,
    ) -> ResearchRun:
        if project_id is not None:
            proj_stmt = (
                select(ResearchProject)
                .join(WorkspaceMember, WorkspaceMember.workspace_id == ResearchProject.workspace_id)
                .where(ResearchProject.id == project_id, WorkspaceMember.user_id == user.id)
            )
            if (await db.execute(proj_stmt)).scalar_one_or_none() is None:
                raise ForbiddenError("Project not found or access denied.")

        run = ResearchRun(
            project_id=project_id,
            owner_id=user.id,
            question=question.strip(),
            status="pending",
            filters=filters or {},
        )
        db.add(run)
        await db.flush()
        return run

    @staticmethod
    async def get_run_for_user(
        db: AsyncSession, run_id: str | uuid.UUID, user: User
    ) -> ResearchRun:
        rid = _to_uuid(run_id)
        stmt = select(ResearchRun).where(ResearchRun.id == rid)
        run = (await db.execute(stmt)).scalar_one_or_none()
        if run is None:
            raise NotFoundError(f"Research run '{run_id}' not found", code="RUN_NOT_FOUND")
        if run.owner_id is not None and run.owner_id != user.id and not user.is_superuser:
            raise ForbiddenError("Access denied to this research run.")
        return run

    @staticmethod
    async def list_runs_for_user(
        db: AsyncSession, user: User, *, project_id: uuid.UUID | None = None, limit: int = 50
    ) -> list[ResearchRun]:
        stmt = select(ResearchRun).where(ResearchRun.owner_id == user.id)
        if project_id is not None:
            stmt = stmt.where(ResearchRun.project_id == project_id)
        stmt = stmt.order_by(desc(ResearchRun.created_at)).limit(limit)
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def persist_run_results(
        db: AsyncSession,
        run: ResearchRun,
        *,
        papers: list[dict[str, Any]],
        passages: list[dict[str, Any]],
        claims: list[dict[str, Any]],
        evidence: list[dict[str, Any]],
        gaps: list[dict[str, Any]],
        report_title: str,
        markdown_content: str,
        structured_content: dict[str, Any] | None,
        citations: list[dict[str, Any]],
    ) -> Report:
        """Persist discovered papers, passages, claims, evidence, gaps, and a versioned report."""
        paper_id_map: dict[str, uuid.UUID] = {}

        for p_data in papers:
            orig_id = str(p_data.get("id") or "")
            source = str(p_data.get("source") or "manual")
            source_id = str(p_data.get("source_id") or orig_id or uuid.uuid4())
            doi = p_data.get("doi")

            existing_paper = None
            if doi:
                existing_paper = (
                    await db.execute(select(Paper).where(Paper.doi == doi))
                ).scalar_one_or_none()
            if existing_paper is None:
                existing_paper = (
                    await db.execute(
                        select(Paper).where(Paper.source == source, Paper.source_id == source_id)
                    )
                ).scalar_one_or_none()

            if existing_paper is None:
                existing_paper = Paper(
                    source=source,
                    source_id=source_id,
                    doi=doi,
                    title=str(p_data.get("title") or "Untitled"),
                    abstract=p_data.get("abstract"),
                    authors=p_data.get("authors") or [],
                    published_year=p_data.get("published_year"),
                    url=p_data.get("url"),
                    pdf_url=p_data.get("pdf_url"),
                    metadata_=p_data.get("metadata") or {},
                )
                db.add(existing_paper)
                await db.flush()

            if orig_id:
                paper_id_map[orig_id] = existing_paper.id

            link_exists = (
                await db.execute(
                    select(ResearchRunPaper).where(
                        ResearchRunPaper.run_id == run.id,
                        ResearchRunPaper.paper_id == existing_paper.id,
                    )
                )
            ).scalar_one_or_none()
            if link_exists is None:
                db.add(
                    ResearchRunPaper(
                        run_id=run.id,
                        paper_id=existing_paper.id,
                        relevance_score=p_data.get("relevance_score"),
                        discovery_source=source,
                    )
                )

        passage_id_map: dict[str, uuid.UUID] = {}
        persisted_passages: list[dict[str, Any]] = []
        for idx, ps_data in enumerate(passages):
            orig_ps_id = str(ps_data.get("id") or "")
            orig_paper_id = str(ps_data.get("paper_id") or "")
            db_paper_id = paper_id_map.get(orig_paper_id)
            if db_paper_id is None:
                continue
            p_index = int(ps_data.get("passage_index", idx))

            existing_ps = (
                await db.execute(
                    select(PaperPassage).where(
                        PaperPassage.paper_id == db_paper_id,
                        PaperPassage.passage_index == p_index,
                    )
                )
            ).scalar_one_or_none()
            if existing_ps is None:
                existing_ps = PaperPassage(
                    paper_id=db_paper_id,
                    passage_index=p_index,
                    text=str(ps_data.get("text") or ""),
                    page_number=ps_data.get("page_number"),
                    section=ps_data.get("section"),
                )
                db.add(existing_ps)
                await db.flush()

            if orig_ps_id:
                passage_id_map[orig_ps_id] = existing_ps.id
            persisted_passages.append(
                {
                    "id": str(existing_ps.id),
                    "paper_id": str(db_paper_id),
                    "text": existing_ps.text,
                    "page_number": existing_ps.page_number,
                    "section": existing_ps.section,
                }
            )

        claim_id_map: dict[str, uuid.UUID] = {}
        persisted_claims: list[dict[str, Any]] = []
        for c_data in claims:
            orig_cid = str(c_data.get("id") or "")
            claim_row = Claim(
                run_id=run.id,
                claim_text=str(c_data.get("claim_text") or ""),
                claim_type=c_data.get("claim_type"),
                verification_status=str(c_data.get("verification_status") or "unverified"),
                confidence=c_data.get("confidence"),
            )
            db.add(claim_row)
            await db.flush()
            if orig_cid:
                claim_id_map[orig_cid] = claim_row.id
            persisted_claims.append(
                {
                    "id": str(claim_row.id),
                    "claim_text": claim_row.claim_text,
                    "verification_status": claim_row.verification_status,
                }
            )

        persisted_evidence: list[dict[str, Any]] = []
        seen_ev_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
        for ev_data in evidence:
            db_cid = claim_id_map.get(str(ev_data.get("claim_id") or ""))
            db_pid = passage_id_map.get(str(ev_data.get("passage_id") or ""))
            if not db_cid or not db_pid or (db_cid, db_pid) in seen_ev_pairs:
                continue
            seen_ev_pairs.add((db_cid, db_pid))
            support_type = str(ev_data.get("support_type") or "contextual")
            db.add(
                ClaimEvidence(
                    claim_id=db_cid,
                    passage_id=db_pid,
                    support_type=support_type,
                    explanation=ev_data.get("explanation"),
                )
            )
            persisted_evidence.append(
                {
                    "claim_id": str(db_cid),
                    "passage_id": str(db_pid),
                    "support_type": support_type,
                }
            )

        for g_data in gaps:
            db.add(
                ResearchGap(
                    run_id=run.id,
                    gap_type=str(g_data.get("gap_type") or "unaddressed"),
                    title=str(g_data.get("title") or "Research Gap")[:255],
                    description=str(g_data.get("description") or ""),
                    suggested_direction=g_data.get("suggested_direction"),
                )
            )

        # Remap citations to persisted UUIDs and run strict provenance audit
        remapped_papers = [
            {**p, "id": str(paper_id_map[str(p["id"])])}
            for p in papers
            if str(p.get("id") or "") in paper_id_map
        ]
        remapped_citations = []
        for idx, cit in enumerate(citations, start=1):
            db_paper_id = paper_id_map.get(str(cit.get("paper_id") or ""))
            db_passage_id = passage_id_map.get(str(cit.get("passage_id") or ""))
            remapped_citations.append(
                {
                    "citation_index": int(cit.get("citation_index") or idx),
                    "inline_tag": str(cit.get("inline_tag") or f"[{idx}]"),
                    "paper_id": str(db_paper_id) if db_paper_id else None,
                    "passage_id": str(db_passage_id) if db_passage_id else None,
                }
            )

        audit = audit_citations_and_provenance(
            papers=remapped_papers,
            passages=persisted_passages,
            claims=persisted_claims,
            evidence=persisted_evidence,
            citations=remapped_citations,
        )

        report = await ResearchRepository.save_report_version(
            db,
            run_id=run.id,
            title=report_title,
            markdown_content=markdown_content,
            structured_content=structured_content,
            citations=[item.model_dump() for item in audit.items],
            citation_audit_score=audit.audit_score,
        )

        run.status = "completed"
        run.completed_at = datetime.now(UTC)
        await db.flush()
        return report

    @staticmethod
    async def save_report_version(
        db: AsyncSession,
        *,
        run_id: str | uuid.UUID,
        title: str,
        markdown_content: str,
        structured_content: dict[str, Any] | None = None,
        citations: list[dict[str, Any]] | None = None,
        citation_audit_score: float | None = None,
    ) -> Report:
        rid = _to_uuid(run_id)
        max_ver_stmt = select(func.coalesce(func.max(Report.version), 0)).where(Report.run_id == rid)
        next_version = int((await db.execute(max_ver_stmt)).scalar_one()) + 1

        report = Report(
            run_id=rid,
            version=next_version,
            title=title,
            markdown_content=markdown_content,
            structured_content=structured_content,
            citation_audit_score=citation_audit_score,
        )
        db.add(report)
        await db.flush()

        for idx, cit in enumerate(citations or [], start=1):
            paper_id = cit.get("paper_id")
            if not paper_id:
                continue
            passage_id = cit.get("passage_id")
            db.add(
                ReportCitation(
                    report_id=report.id,
                    paper_id=_to_uuid(paper_id),
                    passage_id=_to_uuid(passage_id) if passage_id else None,
                    citation_index=int(cit.get("citation_index") or idx),
                    inline_tag=str(cit.get("inline_tag") or f"[{idx}]"),
                    verified=bool(cit.get("verified", False)),
                )
            )
        await db.flush()
        return report

    @staticmethod
    async def list_report_versions(db: AsyncSession, run_id: str | uuid.UUID) -> list[Report]:
        rid = _to_uuid(run_id)
        stmt = (
            select(Report)
            .options(selectinload(Report.citations))
            .where(Report.run_id == rid)
            .order_by(desc(Report.version))
        )
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def get_report_by_id(
        db: AsyncSession, report_id: str | uuid.UUID, user: User
    ) -> Report:
        rep_id = _to_uuid(report_id)
        stmt = (
            select(Report)
            .options(selectinload(Report.citations), selectinload(Report.run))
            .where(Report.id == rep_id)
        )
        report = (await db.execute(stmt)).scalar_one_or_none()
        if report is None:
            raise NotFoundError(f"Report '{report_id}' not found", code="REPORT_NOT_FOUND")
        if (
            report.run
            and report.run.owner_id is not None
            and report.run.owner_id != user.id
            and not user.is_superuser
        ):
            raise ForbiddenError("Access denied to this report.")
        return report

    @staticmethod
    async def get_claims_with_evidence(
        db: AsyncSession, run_id: str | uuid.UUID
    ) -> list[dict[str, Any]]:
        rid = _to_uuid(run_id)
        stmt = (
            select(Claim)
            .options(
                selectinload(Claim.evidence_items)
                .selectinload(ClaimEvidence.passage)
                .selectinload(PaperPassage.paper)
            )
            .where(Claim.run_id == rid)
            .order_by(Claim.created_at)
        )
        claims = list((await db.execute(stmt)).scalars().all())
        output: list[dict[str, Any]] = []
        for c in claims:
            supporting, contradicting, contextual = [], [], []
            for ev in c.evidence_items:
                passage = ev.passage
                paper = passage.paper if passage else None
                item = {
                    "passage_id": str(ev.passage_id),
                    "support_type": ev.support_type,
                    "explanation": ev.explanation,
                    "text": passage.text if passage else None,
                    "page_number": passage.page_number if passage else None,
                    "section": passage.section if passage else None,
                    "paper_id": str(paper.id) if paper else None,
                    "paper_title": paper.title if paper else None,
                    "published_year": paper.published_year if paper else None,
                }
                if ev.support_type == "supporting":
                    supporting.append(item)
                elif ev.support_type == "contradicting":
                    contradicting.append(item)
                else:
                    contextual.append(item)
            output.append(
                {
                    "id": str(c.id),
                    "run_id": str(c.run_id),
                    "claim_text": c.claim_text,
                    "claim_type": c.claim_type,
                    "verification_status": c.verification_status,
                    "confidence": float(c.confidence) if c.confidence is not None else None,
                    "supporting_evidence": supporting,
                    "contradicting_evidence": contradicting,
                    "contextual_evidence": contextual,
                }
            )
        return output

    @staticmethod
    async def get_gaps(db: AsyncSession, run_id: str | uuid.UUID) -> list[ResearchGap]:
        rid = _to_uuid(run_id)
        stmt = select(ResearchGap).where(ResearchGap.run_id == rid).order_by(ResearchGap.created_at)
        return list((await db.execute(stmt)).scalars().all())
