"""Multi-Agent Research Pipeline built with LangGraph + Google Gemini.

Orchestrates 9 specialized cooperating agents in a conditional, bounded state machine:
1. Research Director
2. Research Planner
3. Literature Discovery Agent
4. Document Intelligence Agent
5. Evidence Retrieval Agent
6. Scientific Reasoning Agent
7. Evidence Verification Agent
8. Research Gap Analyst
9. Reviewer & Synthesizer

Supports both stateless `.invoke()`/`.ainvoke()` and checkpointed execution via
LangGraph `MemorySaver` for resumable, observable, and cancellable workflows.
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

import app.core.network  # noqa: F401 - ensure IPv4 precedence on Windows
from app.agents.specialists import (
    document_intelligence_node,
    evidence_retrieval_node,
    evidence_verification_node,
    gap_analysis_node,
    literature_discovery_node,
    research_director_node,
    research_planner_node,
    reviewer_synthesizer_node,
    scientific_reasoning_node,
)

logger = logging.getLogger("ai_service.research_graph")


class ResearchGraphState(TypedDict, total=False):
    # Core inputs & outputs (backward compatible)
    question: str
    run_id: str
    papers: list[dict[str, Any]]
    passages: list[dict[str, Any]]
    sub_queries: list[str]
    claims: list[dict[str, Any]]
    claim_evidence: list[dict[str, Any]]
    report_title: str
    markdown_content: str
    structured_content: dict[str, Any]

    # Phase 6 orchestration, limits & telemetry
    status: str
    iteration: int
    max_iterations: int
    max_papers: int
    max_documents: int
    max_agent_executions: int
    enable_iterative_discovery: bool
    strict_llm: bool
    cancelled: bool
    filters: dict[str, Any]
    director_plan: dict[str, Any]
    planner_output: dict[str, Any]
    methodologies: list[str]
    datasets_and_metrics: list[str]
    limitations: list[str]
    extraction_failures: list[str]
    retrieved_contexts: dict[str, list[dict[str, Any]]]
    hypotheses: list[str]
    uncertainty_notes: list[str]
    research_gaps: list[dict[str, Any]]
    follow_up_queries: list[str]
    review_result: dict[str, Any]
    citations: list[dict[str, Any]]
    agent_executions: list[dict[str, Any]]
    workflow_events: list[dict[str, Any]]
    errors: list[str]


def _wrap_node(async_fn: Any) -> RunnableLambda:
    """Wrap an async agent node so LangGraph supports both sync invoke and async ainvoke."""

    def _sync_wrapper(state: ResearchGraphState) -> dict[str, Any]:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(async_fn(state))
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, async_fn(state)).result()

    return RunnableLambda(func=_sync_wrapper, afunc=async_fn)


def _route_after_review(state: ResearchGraphState) -> str:
    """Conditional edge routing back to literature_discovery or terminating at END."""
    if state.get("cancelled") or state.get("status") in {"failed", "cancelled"}:
        return END

    review = state.get("review_result") or {}
    if not review.get("needs_additional_research"):
        return END

    iteration = int(state.get("iteration", 0))
    max_iterations = int(state.get("max_iterations", 2))
    max_execs = int(state.get("max_agent_executions", 45))
    exec_count = len(state.get("agent_executions") or [])

    if iteration >= max_iterations or exec_count >= max_execs:
        logger.info(
            "Bounded termination enforced (iteration=%d/%d, execs=%d/%d)",
            iteration,
            max_iterations,
            exec_count,
            max_execs,
        )
        return END

    logger.info("Routing to additional literature discovery (iteration=%d)", iteration)
    return "literature_discovery"


def build_research_graph(checkpointer: Any | None = None):
    """Build and compile the 9-agent conditional LangGraph research workflow."""
    workflow = StateGraph(ResearchGraphState)

    workflow.add_node("research_director", _wrap_node(research_director_node))
    workflow.add_node("research_planner", _wrap_node(research_planner_node))
    workflow.add_node("literature_discovery", _wrap_node(literature_discovery_node))
    workflow.add_node("document_intelligence", _wrap_node(document_intelligence_node))
    workflow.add_node("evidence_retrieval", _wrap_node(evidence_retrieval_node))
    workflow.add_node("scientific_reasoning", _wrap_node(scientific_reasoning_node))
    workflow.add_node("evidence_verification", _wrap_node(evidence_verification_node))
    workflow.add_node("gap_analyst", _wrap_node(gap_analysis_node))
    workflow.add_node("reviewer_synthesizer", _wrap_node(reviewer_synthesizer_node))

    workflow.set_entry_point("research_director")
    workflow.add_edge("research_director", "research_planner")
    workflow.add_edge("research_planner", "literature_discovery")
    workflow.add_edge("literature_discovery", "document_intelligence")
    workflow.add_edge("document_intelligence", "evidence_retrieval")
    workflow.add_edge("evidence_retrieval", "scientific_reasoning")
    workflow.add_edge("scientific_reasoning", "evidence_verification")
    workflow.add_edge("evidence_verification", "gap_analyst")
    workflow.add_edge("gap_analyst", "reviewer_synthesizer")

    workflow.add_conditional_edges(
        "reviewer_synthesizer",
        _route_after_review,
        {
            "literature_discovery": "literature_discovery",
            END: END,
        },
    )

    if checkpointer is not None:
        return workflow.compile(checkpointer=checkpointer)
    return workflow.compile()


memory_checkpointer = MemorySaver()
research_graph = build_research_graph()
checkpointed_research_graph = build_research_graph(checkpointer=memory_checkpointer)
