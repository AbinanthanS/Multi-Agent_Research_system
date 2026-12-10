"""Async Background Research Run Manager with Checkpointing and Cancellation.

Manages non-blocking multi-agent workflow executions, tracks live agent steps,
token/cost metrics from centralized Gemini usage tracker, and supports cancellation.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from app.agents.research_graph import checkpointed_research_graph
from app.core.config import get_settings
from app.database.session import get_db_session
from app.llm.gemini_client import gemini_client
from app.models.entities import AgentExecution, ResearchRun
from app.repositories.research_repository import ResearchRepository

logger = logging.getLogger("research_os.agents.run_manager")


async def _persist_completed_run(run_id: str, final_state: dict[str, Any]) -> None:
    """Persist completed run results & agent execution telemetry to PostgreSQL if configured."""
    settings = get_settings()
    if not settings.effective_database_url or settings.ENVIRONMENT == "test":
        return
    try:
        import uuid as _uuid

        from sqlalchemy import select

        rid = _uuid.UUID(run_id)
        async for db in get_db_session():
            run = (
                await db.execute(select(ResearchRun).where(ResearchRun.id == rid))
            ).scalar_one_or_none()
            if run is None:
                return
            for ex in final_state.get("agent_executions") or []:
                db.add(
                    AgentExecution(
                        run_id=rid,
                        agent_name=str(ex.get("agent_name") or "unknown"),
                        status=str(ex.get("status") or "completed"),
                        error_message=ex.get("error"),
                        tokens_in=int(ex.get("tokens_in") or 0),
                        tokens_out=int(ex.get("tokens_out") or 0),
                        output_payload={"summary": ex.get("summary")},
                    )
                )
            await ResearchRepository.persist_run_results(
                db,
                run,
                papers=final_state.get("papers") or [],
                passages=final_state.get("passages") or [],
                claims=final_state.get("claims") or [],
                evidence=final_state.get("claim_evidence") or [],
                gaps=final_state.get("research_gaps") or [],
                report_title=final_state.get("report_title") or f"Report: {run.question}",
                markdown_content=final_state.get("markdown_content") or "",
                structured_content=final_state.get("structured_content"),
                citations=final_state.get("citations") or [],
            )
            break
    except Exception as exc:
        logger.warning("Could not persist background run %s to PostgreSQL: %s", run_id, exc)


class RunStateManager:
    """In-process coordinator for background checkpointed LangGraph runs."""

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._runs: dict[str, dict[str, Any]] = {}
        self._cancelled_ids: set[str] = set()

    def build_initial_state(
        self,
        *,
        run_id: str,
        question: str,
        papers: list[dict[str, Any]] | None = None,
        passages: list[dict[str, Any]] | None = None,
        filters: dict[str, Any] | None = None,
        max_iterations: int = 2,
        max_papers: int = 15,
        max_documents: int = 5,
        max_agent_executions: int = 45,
        enable_iterative_discovery: bool = False,
        strict_llm: bool = False,
    ) -> dict[str, Any]:
        return {
            "run_id": run_id,
            "question": question,
            "papers": papers or [],
            "passages": passages or [],
            "sub_queries": [],
            "claims": [],
            "claim_evidence": [],
            "report_title": "",
            "markdown_content": "",
            "structured_content": {},
            "status": "pending",
            "iteration": 0,
            "max_iterations": max_iterations,
            "max_papers": max_papers,
            "max_documents": max_documents,
            "max_agent_executions": max_agent_executions,
            "enable_iterative_discovery": enable_iterative_discovery,
            "strict_llm": strict_llm,
            "cancelled": False,
            "filters": filters or {},
            "agent_executions": [],
            "workflow_events": [],
            "errors": [],
        }

    async def start_run(
        self,
        *,
        run_id: str,
        question: str,
        papers: list[dict[str, Any]] | None = None,
        passages: list[dict[str, Any]] | None = None,
        filters: dict[str, Any] | None = None,
        max_iterations: int = 2,
        max_papers: int = 15,
        max_documents: int = 5,
        enable_iterative_discovery: bool = False,
        strict_llm: bool = False,
    ) -> dict[str, Any]:
        """Launch a checkpointed multi-agent workflow asynchronously in the background."""
        self._cancelled_ids.discard(run_id)
        initial_state = self.build_initial_state(
            run_id=run_id,
            question=question,
            papers=papers,
            passages=passages,
            filters=filters,
            max_iterations=max_iterations,
            max_papers=max_papers,
            max_documents=max_documents,
            enable_iterative_discovery=enable_iterative_discovery,
            strict_llm=strict_llm,
        )
        initial_state["status"] = "running"

        self._runs[run_id] = {
            "run_id": run_id,
            "question": question,
            "status": "running",
            "started_at": datetime.now(UTC).isoformat(),
            "completed_at": None,
            "state": initial_state,
        }

        async def _execute() -> None:
            config = {"configurable": {"thread_id": run_id}}
            try:
                latest_state: dict[str, Any] = dict(initial_state)
                async for update in checkpointed_research_graph.astream(
                    initial_state, config=config, stream_mode="values"
                ):
                    if run_id in self._cancelled_ids:
                        update["cancelled"] = True
                        update["status"] = "cancelled"
                    latest_state = dict(update)
                    self._runs[run_id]["state"] = latest_state
                    self._runs[run_id]["status"] = latest_state.get("status", "running")
                    if run_id in self._cancelled_ids:
                        break

                final_status = (
                    "cancelled"
                    if run_id in self._cancelled_ids
                    else latest_state.get("status", "completed")
                )
                self._runs[run_id]["status"] = final_status
                self._runs[run_id]["completed_at"] = datetime.now(UTC).isoformat()
                if final_status == "completed":
                    await _persist_completed_run(run_id, latest_state)
            except asyncio.CancelledError:
                self._runs[run_id]["status"] = "cancelled"
                self._runs[run_id]["completed_at"] = datetime.now(UTC).isoformat()
                logger.info("Background research run %s cancelled.", run_id)
            except Exception as exc:
                logger.exception("Background research run %s failed: %s", run_id, exc)
                self._runs[run_id]["status"] = "failed"
                self._runs[run_id]["completed_at"] = datetime.now(UTC).isoformat()
                self._runs[run_id]["state"].setdefault("errors", []).append(str(exc))

        task = asyncio.create_task(_execute())
        self._tasks[run_id] = task
        return self.get_status(run_id)

    def get_status(self, run_id: str) -> dict[str, Any]:
        """Retrieve current workflow progress, agent executions, events, and token usage."""
        rec = self._runs.get(run_id)
        if rec is None:
            return {"run_id": run_id, "status": "not_found"}

        state = rec.get("state") or {}
        usage = asdict(gemini_client.usage_tracker.get_run_summary(run_id))

        payload: dict[str, Any] = {
            "run_id": run_id,
            "question": rec.get("question"),
            "status": rec.get("status", "unknown"),
            "iteration": state.get("iteration", 0),
            "max_iterations": state.get("max_iterations", 2),
            "started_at": rec.get("started_at"),
            "completed_at": rec.get("completed_at"),
            "papers_count": len(state.get("papers") or []),
            "passages_count": len(state.get("passages") or []),
            "claims_count": len(state.get("claims") or []),
            "gaps_count": len(state.get("research_gaps") or []),
            "agent_executions": state.get("agent_executions") or [],
            "workflow_events": state.get("workflow_events") or [],
            "errors": state.get("errors") or [],
            "usage": usage,
        }
        if rec.get("status") == "completed":
            payload["result"] = {
                "papers": state.get("papers") or [],
                "passages": state.get("passages") or [],
                "claims": state.get("claims") or [],
                "evidence": state.get("claim_evidence") or [],
                "gaps": state.get("research_gaps") or [],
                "report": {
                    "title": state.get("report_title", ""),
                    "markdown_content": state.get("markdown_content", ""),
                    "structured_content": state.get("structured_content", {}),
                },
            }
        return payload

    async def cancel_run(self, run_id: str) -> dict[str, Any]:
        """Request cancellation of an active background research run."""
        self._cancelled_ids.add(run_id)
        rec = self._runs.get(run_id)
        if rec is not None:
            rec["status"] = "cancelled"
            rec["state"]["cancelled"] = True
            rec["state"]["status"] = "cancelled"
            rec["completed_at"] = datetime.now(UTC).isoformat()

        task = self._tasks.get(run_id)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        return self.get_status(run_id)

    def clear(self) -> None:
        self._tasks.clear()
        self._runs.clear()
        self._cancelled_ids.clear()


run_manager = RunStateManager()
