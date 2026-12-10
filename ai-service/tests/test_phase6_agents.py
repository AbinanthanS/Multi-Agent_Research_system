"""Unit and integration tests for Phase 6: 9-Agent Conditional LangGraph Workflow."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.research_graph import checkpointed_research_graph, research_graph
from app.agents.run_manager import run_manager
from app.core.errors import GeminiError
from app.llm.gemini_client import GenerationResult, StructuredResult, UsageRecord
from app.main import app
from app.providers.discovery import DiscoveryResult, NormalizedPaper, ProviderStatus
from app.schemas.agents import (
    AtomicClaimItem,
    DirectorPlan,
    DocumentIntelligenceOutput,
    GapAnalysisOutput,
    PlannerOutput,
    ReasoningOutput,
    ResearchGapItem,
    VerificationItem,
    VerificationOutput,
)


def _sample_state(**overrides) -> dict:
    base = run_manager.build_initial_state(
        run_id="run-p6-test",
        question="How does hybrid RAG improve scientific claim verification?",
        papers=[
            {
                "id": "paper-1",
                "title": "Hybrid RAG for Scientific Verification",
                "abstract": "Combining BM25 with dense embeddings improves claim verification recall.",
                "authors": ["Alice", "Bob"],
                "published_year": 2024,
                "url": "https://arxiv.org/abs/2401.00001",
            }
        ],
        passages=[
            {
                "id": "p-1",
                "paper_id": "paper-1",
                "passage_index": 0,
                "text": "Hybrid retrieval with Reciprocal Rank Fusion improved verification recall by 19% on SciFact.",
                "page_number": 1,
                "section": "Results",
            },
            {
                "id": "p-2",
                "paper_id": "paper-1",
                "passage_index": 1,
                "text": "Limitations include quadratic memory cost in cross-encoder reranking over long documents.",
                "page_number": 4,
                "section": "Limitations",
            },
        ],
    )
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_all_nine_agents_execute_and_produce_report():
    """Verify all 9 specialist agents execute, log telemetry, and build 14-section report."""
    final_state = await research_graph.ainvoke(_sample_state())

    assert final_state["status"] == "completed"
    executed_agents = [e["agent_name"] for e in final_state["agent_executions"]]
    expected_agents = [
        "research_director",
        "research_planner",
        "literature_discovery",
        "document_intelligence",
        "evidence_retrieval",
        "scientific_reasoning",
        "evidence_verification",
        "gap_analyst",
        "reviewer_synthesizer",
    ]
    assert executed_agents == expected_agents

    assert len(final_state["sub_queries"]) == 4
    assert len(final_state["claims"]) >= 1
    assert len(final_state["claim_evidence"]) >= 1
    assert len(final_state["research_gaps"]) >= 1
    assert len(final_state["citations"]) == 1
    assert final_state["citations"][0]["verified"] is True
    assert "## 1. Executive Summary" in final_state["markdown_content"]
    assert "## 14. References" in final_state["markdown_content"]


@pytest.mark.asyncio
async def test_nine_agents_with_mocked_gemini_structured_outputs(monkeypatch):
    """Verify structured Pydantic generation and prompt versioning across agents."""
    from app.agents import specialists

    async def fake_structured(prompt, schema, **kwargs):
        usage = UsageRecord(
            model="gemini-3.5-flash-lite",
            operation="generate_structured",
            input_tokens=50,
            output_tokens=25,
            total_tokens=75,
        )
        if schema is DirectorPlan:
            parsed = DirectorPlan(
                objective_summary="Evaluate hybrid RAG verification",
                scope_boundaries="2020-2026 peer-reviewed NLP literature",
                max_iterations=1,
                min_papers_required=1,
                min_claims_required=1,
            )
        elif schema is PlannerOutput:
            parsed = PlannerOutput(
                sub_questions=[
                    "How does RRF fusion affect recall?",
                    "What are cross-encoder latency trade-offs?",
                ],
                research_dimensions=["retrieval", "latency"],
                search_queries=["hybrid rag scifact"],
                evidence_requirements=["quantitative benchmarks"],
            )
        elif schema is DocumentIntelligenceOutput:
            parsed = DocumentIntelligenceOutput(
                methodologies=["BM25 + Dense Vector RRF"],
                datasets_and_metrics=["SciFact Recall@10"],
                limitations=["Quadratic cross-encoder cost"],
            )
        elif schema is ReasoningOutput:
            parsed = ReasoningOutput(
                claims=[
                    AtomicClaimItem(
                        claim_text="RRF improves verification recall by 19% on SciFact.",
                        claim_type="finding",
                        is_empirical=True,
                        passage_indices=[0],
                    )
                ],
                hypotheses=["Two-stage RRF balances recall and latency."],
            )
        elif schema is VerificationOutput:
            parsed = VerificationOutput(
                assessments=[
                    VerificationItem(
                        pair_index=0,
                        support_type="supporting",
                        verification_status="supported",
                        explanation="Passage p-1 explicitly reports a 19% recall gain on SciFact.",
                    )
                ],
                uncertainty_notes=[],
            )
        elif schema is GapAnalysisOutput:
            parsed = GapAnalysisOutput(
                gaps=[
                    ResearchGapItem(
                        gap_type="methodological",
                        title="Long-document evaluation scarcity",
                        description="Benchmarks focus on abstract-length claims.",
                        is_retrieval_gap=False,
                        suggested_direction="Evaluate on full-text PDF claim verification.",
                    )
                ],
                follow_up_queries=[],
            )
        else:
            raise AssertionError(f"Unexpected schema {schema}")

        return StructuredResult(
            parsed=parsed,
            raw_text=parsed.model_dump_json(),
            model="gemini-3.5-flash-lite",
            usage=usage,
            prompt_name=kwargs.get("prompt_name"),
            prompt_version=kwargs.get("prompt_version"),
        )

    async def fake_text(prompt, **kwargs):
        return GenerationResult(
            text="# Synthesized Report\n\n" + ("Grounded evidence synthesis. " * 25),
            model="gemini-3.5-flash-lite",
            usage=UsageRecord(
                model="gemini-3.5-flash-lite",
                operation="generate_text",
                input_tokens=100,
                output_tokens=200,
                total_tokens=300,
            ),
        )

    monkeypatch.setattr(specialists.gemini_client, "_settings_override", SimpleNamespace(
        AI_PROVIDER="gemini", GEMINI_API_KEY="fake-key", GEMINI_MODEL="gemini-3.5-flash-lite",
        GEMINI_EMBEDDING_MODEL="gemini-embedding-001", GEMINI_EMBEDDING_DIMENSIONS=768,
        GEMINI_TEMPERATURE=0.2, GEMINI_MAX_OUTPUT_TOKENS=4096, GEMINI_TIMEOUT_SECONDS=10.0,
        GEMINI_MAX_RETRIES=0, GEMINI_MAX_TOKENS_PER_RUN=100000, GEMINI_MAX_REQUESTS_PER_RUN=50,
    ))
    monkeypatch.setattr(specialists.gemini_client, "generate_structured", fake_structured)
    monkeypatch.setattr(specialists.gemini_client, "generate_text", fake_text)
    # Disable real embedding calls inside evidence_retrieval
    monkeypatch.setattr("app.services.retrieval.embedding_service.embed_query", AsyncMock(return_value=None))

    try:
        final_state = await research_graph.ainvoke(_sample_state(max_iterations=1))
    finally:
        monkeypatch.setattr(specialists.gemini_client, "_settings_override", None)

    assert final_state["status"] == "completed"
    assert final_state["claims"][0]["verification_status"] == "supported"
    assert final_state["claims"][0]["claim_text"] == "RRF improves verification recall by 19% on SciFact."
    assert final_state["research_gaps"][0]["title"] == "Long-document evaluation scarcity"
    assert "Synthesized Report" in final_state["markdown_content"]
    # Verify token telemetry captured
    director_exec = next(e for e in final_state["agent_executions"] if e["agent_name"] == "research_director")
    assert director_exec["tokens_in"] == 50
    assert director_exec["prompt_version"] == "v1.0.0"


@pytest.mark.asyncio
async def test_conditional_iterative_discovery_and_bounded_termination(monkeypatch):
    """Verify Reviewer triggers additional literature discovery once and halts at max_iterations."""
    discovery_mock = AsyncMock(
        return_value=DiscoveryResult(
            query="follow up",
            discovered_count=1,
            papers=[
                NormalizedPaper(
                    source="arxiv",
                    source_id="2402.55555",
                    title="Follow-up Empirical Benchmark",
                    abstract="Follow-up study confirms multi-agent RAG precision.",
                    published_year=2024,
                )
            ],
            providers={"arxiv": ProviderStatus(status="succeeded", count=1)},
        )
    )
    monkeypatch.setattr("app.agents.specialists.discover_papers", discovery_mock)
    monkeypatch.setattr("app.services.ingestion.embedding_service._is_available", lambda: False)

    # Start with 1 paper and enable_iterative_discovery=True, max_iterations=2
    # Gap analyst creates a retrieval_gap when papers < 2 -> triggers 1 extra iteration -> stops at iteration=1 (max_iterations=2)
    initial = _sample_state(
        enable_iterative_discovery=True,
        max_iterations=2,
    )
    final_state = await research_graph.ainvoke(initial)

    assert final_state["status"] == "completed"
    assert final_state["iteration"] == 1
    assert len(final_state["papers"]) == 2
    assert discovery_mock.await_count == 1
    # Ensure reviewer ran twice (once triggering loop, once finalizing)
    reviewer_runs = [e for e in final_state["agent_executions"] if e["agent_name"] == "reviewer_synthesizer"]
    assert len(reviewer_runs) == 2


@pytest.mark.asyncio
async def test_strict_llm_failure_does_not_produce_fake_report(monkeypatch):
    """Ensure failures halt workflow with status='failed' and HTTP 503 instead of fake success."""
    from app.agents import specialists

    monkeypatch.setattr(specialists.gemini_client, "_settings_override", SimpleNamespace(
        AI_PROVIDER="gemini", GEMINI_API_KEY="fake-key", GEMINI_MODEL="gemini-3.5-flash-lite",
        GEMINI_EMBEDDING_MODEL="gemini-embedding-001", GEMINI_EMBEDDING_DIMENSIONS=768,
        GEMINI_TEMPERATURE=0.2, GEMINI_MAX_OUTPUT_TOKENS=4096, GEMINI_TIMEOUT_SECONDS=10.0,
        GEMINI_MAX_RETRIES=0, GEMINI_MAX_TOKENS_PER_RUN=100000, GEMINI_MAX_REQUESTS_PER_RUN=50,
    ))
    monkeypatch.setattr(
        specialists.gemini_client,
        "generate_structured",
        AsyncMock(side_effect=GeminiError("Simulated Gemini outage")),
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/research/execute",
                json={
                    "run_id": "run-fail-test",
                    "question": "What happens when Gemini fails?",
                    "papers": [
                        {
                            "id": "p-fail",
                            "title": "Test Paper",
                            "abstract": "Abstract text.",
                        }
                    ],
                    "strict_llm": True,
                },
            )
            assert resp.status_code == 503
            data = resp.json()
            assert data["error"]["code"] == "RESEARCH_WORKFLOW_FAILED"
    finally:
        monkeypatch.setattr(specialists.gemini_client, "_settings_override", None)


@pytest.mark.asyncio
async def test_checkpointed_graph_and_background_run_lifecycle():
    """Verify LangGraph checkpointing plus background /start, /status, and /cancel APIs."""
    run_manager.clear()
    run_id = "run-bg-checkpoint-1"

    # 1. Verify checkpointed graph persists state by thread_id
    cfg = {"configurable": {"thread_id": "thread-chk-1"}}
    res = await checkpointed_research_graph.ainvoke(_sample_state(run_id="chk-1"), config=cfg)
    assert res["status"] == "completed"
    snapshot = checkpointed_research_graph.get_state(cfg)
    assert snapshot.values["status"] == "completed"

    # 2. Verify background /start -> /status -> completion
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        start_resp = await client.post(
            f"/api/v1/research/runs/{run_id}/start",
            json={
                "run_id": run_id,
                "question": "How do multi-agent systems verify scientific claims?",
                "papers": [
                    {
                        "id": "p-bg-1",
                        "title": "Agentic Verification",
                        "abstract": "Multi-agent verification improves factual precision.",
                    }
                ],
            },
        )
        assert start_resp.status_code == 200
        assert start_resp.json()["status"] in {"running", "completed"}

        # Wait briefly for background task to finish
        for _ in range(30):
            st = await client.get(f"/api/v1/research/runs/{run_id}/status")
            assert st.status_code == 200
            if st.json()["status"] == "completed":
                break
            await asyncio.sleep(0.05)

        final_st = (await client.get(f"/api/v1/research/runs/{run_id}/status")).json()
        assert final_st["status"] == "completed"
        assert len(final_st["agent_executions"]) == 9
        assert "result" in final_st

        # 3. Test cancellation endpoint
        cancel_id = "run-bg-cancel-1"
        await client.post(
            f"/api/v1/research/runs/{cancel_id}/start",
            json={
                "run_id": cancel_id,
                "question": "Cancellation test question",
                "papers": [{"id": "p-c", "title": "Paper", "abstract": "Text"}],
            },
        )
        cancel_resp = await client.post(f"/api/v1/research/runs/{cancel_id}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"

        # 4. Regression check: start background run with NormalizedPaper payload lacking explicit 'id'
        norm_id = "run-bg-norm-paper"
        norm_resp = await client.post(
            f"/api/v1/research/runs/{norm_id}/start",
            json={
                "run_id": norm_id,
                "question": "How do discovered papers without id field validate?",
                "papers": [
                    {
                        "source": "arxiv",
                        "source_id": "2401.00099",
                        "doi": None,
                        "title": "Discovered Paper Without Explicit ID",
                        "abstract": "Abstract text.",
                        "authors": ["Author A"],
                        "published_year": 2024,
                        "url": "https://arxiv.org/abs/2401.00099",
                        "pdf_url": None,
                        "relevance_score": 0.85,
                        "metadata": {"categories": ["cs.AI"]},
                    }
                ],
                "filters": {"maxPapers": 20, "maxIterations": 2},
                "max_iterations": 2,
                "enable_iterative_discovery": False,
            },
        )
        assert norm_resp.status_code == 200
        assert norm_resp.json()["status"] in {"running", "completed"}
