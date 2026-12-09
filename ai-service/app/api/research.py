"""Research execution router.

Exposes the multi-agent research workflow endpoints:
- POST /api/v1/research/execute            — Execute full 9-agent pipeline
- POST /api/v1/research/runs/{id}/start    — Start non-blocking background run
- GET  /api/v1/research/runs/{id}/status   — Poll persisted/live run state & telemetry
- POST /api/v1/research/runs/{id}/cancel   — Cancel active background run
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter

from app.agents.research_graph import research_graph
from app.agents.run_manager import run_manager
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.schemas.research import (
    ResearchExecuteRequest,
    ResearchExecuteResponse,
)
from app.services.chunking import process_paper_into_passages
from app.services.pdf_extractor import (
    download_pdf_safely,
    extract_pdf_pages_and_sections,
)
from app.services.vector_search import embed_and_store_passages

logger = logging.getLogger("ai_service.api.research")

router = APIRouter(prefix="/api/v1/research", tags=["research"])


async def _process_single_paper(
    paper_dict: dict, download_pdf: bool = True
) -> list[dict]:
    """Download PDF if available and permitted, otherwise chunk abstract."""
    paper_id = paper_dict["id"]
    pdf_url = paper_dict.get("pdf_url")
    title = paper_dict.get("title", "Untitled")
    abstract = paper_dict.get("abstract")

    extracted_pages = []

    if download_pdf and pdf_url:
        try:
            logger.info(
                "Attempting PDF download for paper %s from %s", paper_id, pdf_url
            )
            pdf_bytes = await download_pdf_safely(pdf_url, timeout_secs=10.0)
            pages = extract_pdf_pages_and_sections(pdf_bytes)
            extracted_pages = pages[:8]
            logger.info(
                "Extracted %d pages for paper %s", len(extracted_pages), paper_id
            )
        except Exception as exc:
            logger.warning(
                "Failed to download/extract PDF for %s: %s. Using abstract fallback.",
                paper_id,
                exc,
            )

    return process_paper_into_passages(
        paper_id=paper_id,
        title=title,
        abstract=abstract,
        extracted_pages=extracted_pages,
    )


@router.post("/execute", response_model=ResearchExecuteResponse)
async def execute_research(payload: ResearchExecuteRequest) -> ResearchExecuteResponse:
    """Execute end-to-end 9-agent research pipeline for a given run and question."""
    logger.info(
        "Beginning 9-agent research execution for run %s: '%s' (%d candidate papers)",
        payload.run_id,
        payload.question,
        len(payload.papers),
    )

    papers_data = [p.model_dump() for p in payload.papers]
    all_passages: list[dict] = []

    if papers_data:
        tasks = [
            _process_single_paper(p, download_pdf=(idx < 3))
            for idx, p in enumerate(papers_data)
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for r in results:
            if isinstance(r, list):
                all_passages.extend(r)

        try:
            all_passages = await embed_and_store_passages(all_passages, run_id=payload.run_id)
        except Exception as exc:
            logger.warning("Embedding step failed (non-fatal): %s", exc)

    initial_state = run_manager.build_initial_state(
        run_id=payload.run_id,
        question=payload.question,
        papers=papers_data,
        passages=all_passages,
        filters=payload.filters,
        max_iterations=payload.max_iterations,
        max_papers=payload.max_papers,
        max_documents=payload.max_documents,
        enable_iterative_discovery=payload.enable_iterative_discovery,
        strict_llm=payload.strict_llm,
    )

    final_state = await research_graph.ainvoke(initial_state)

    if final_state.get("status") == "failed":
        raise ServiceUnavailableError(
            message="Research workflow failed during multi-agent execution.",
            code="RESEARCH_WORKFLOW_FAILED",
            details={"errors": final_state.get("errors", [])},
        )

    return ResearchExecuteResponse(
        run_id=payload.run_id,
        status=final_state.get("status", "completed"),
        passages=final_state.get("passages", all_passages),
        claims=final_state.get("claims", []),
        evidence=final_state.get("claim_evidence", []),
        gaps=final_state.get("research_gaps", []),
        agent_executions=final_state.get("agent_executions", []),
        workflow_events=final_state.get("workflow_events", []),
        errors=final_state.get("errors", []),
        report={
            "title": final_state.get("report_title", ""),
            "markdown_content": final_state.get("markdown_content", ""),
            "structured_content": final_state.get("structured_content", {}),
        },
    )


@router.post("/runs/{run_id}/start")
async def start_background_run(run_id: str, payload: ResearchExecuteRequest):
    """Start a non-blocking checkpointed 9-agent workflow in the background."""
    papers_data = [p.model_dump() for p in payload.papers]
    return await run_manager.start_run(
        run_id=run_id,
        question=payload.question,
        papers=papers_data,
        filters=payload.filters,
        max_iterations=payload.max_iterations,
        max_papers=payload.max_papers,
        max_documents=payload.max_documents,
        enable_iterative_discovery=payload.enable_iterative_discovery,
        strict_llm=payload.strict_llm,
    )


@router.get("/runs/{run_id}/status")
async def get_run_status(run_id: str):
    """Retrieve live/persisted progress, agent execution records, and token usage."""
    status_data = run_manager.get_status(run_id)
    if status_data.get("status") == "not_found":
        raise NotFoundError(f"Research run '{run_id}' not found", code="RUN_NOT_FOUND")
    return status_data


@router.post("/runs/{run_id}/cancel")
async def cancel_background_run(run_id: str):
    """Cancel an active background research run cleanly."""
    status_data = run_manager.get_status(run_id)
    if status_data.get("status") == "not_found":
        raise NotFoundError(f"Research run '{run_id}' not found", code="RUN_NOT_FOUND")
    return await run_manager.cancel_run(run_id)
