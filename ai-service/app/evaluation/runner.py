"""Reproducible Benchmark Experiment Runner (E1–E5)."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.research_graph import research_graph
from app.agents.run_manager import run_manager
from app.core.config import get_settings
from app.evaluation.dataset import DATASET_VERSION, DEFAULT_BENCHMARK_CASES
from app.evaluation.metrics import (
    mean_reciprocal_rank,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)
from app.llm.gemini_client import gemini_client
from app.services.citation_audit import audit_citations_and_provenance
from app.services.retrieval import (
    RetrievalMode,
    bm25_search_in_memory,
    dense_search_in_memory,
    reciprocal_rank_fusion,
    rerank_passages,
)

ExperimentId = Literal["E1", "E2", "E3", "E4", "E5"]


class ExperimentReport(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    experiment_id: ExperimentId
    name: str
    dataset_version: str = DATASET_VERSION
    model_name: str
    prompt_version: str = "v1.1.0"
    configuration: dict[str, Any] = Field(default_factory=dict)
    variants: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


_EVAL_HISTORY: list[ExperimentReport] = []


def _run_retrieval_mode(
    mode: RetrievalMode,
    query: str,
    query_embedding: list[float],
    passages: list[dict[str, Any]],
    k: int = 3,
) -> list[str]:
    if mode == "bm25":
        return [p.id for p in bm25_search_in_memory(query, passages, top_k=k)]
    if mode == "dense":
        return [p.id for p in dense_search_in_memory(query_embedding, passages, top_k=k)]
    sparse = bm25_search_in_memory(query, passages, top_k=10)
    dense = dense_search_in_memory(query_embedding, passages, top_k=10)
    fused = reciprocal_rank_fusion(dense, sparse)
    if mode == "hybrid":
        return [p.id for p in fused[:k]]
    return [p.id for p in rerank_passages(query, fused, top_k=k)]


async def run_retrieval_comparison(k: int = 2) -> ExperimentReport:
    """E3: Compare BM25, Dense, Hybrid RRF, and Hybrid+Rerank over ground-truth cases."""
    settings = get_settings()
    modes: list[RetrievalMode] = ["bm25", "dense", "hybrid", "hybrid_rerank"]
    variants: list[dict[str, Any]] = []

    for mode in modes:
        t0 = time.perf_counter()
        recalls, precisions, mrrs, ndcgs = [], [], [], []
        for case in DEFAULT_BENCHMARK_CASES:
            retrieved = _run_retrieval_mode(
                mode, case.question, case.query_embedding, case.passages, k=k
            )
            rel = set(case.relevant_passage_ids)
            recalls.append(recall_at_k(retrieved, rel, k))
            precisions.append(precision_at_k(retrieved, rel, k))
            mrrs.append(mean_reciprocal_rank(retrieved, rel))
            ndcgs.append(ndcg_at_k(retrieved, rel, k))

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        n = len(DEFAULT_BENCHMARK_CASES)
        variants.append(
            {
                "variant": mode,
                "recall_at_k": round(sum(recalls) / n, 4),
                "precision_at_k": round(sum(precisions) / n, 4),
                "mrr": round(sum(mrrs) / n, 4),
                "ndcg_at_k": round(sum(ndcgs) / n, 4),
                "latency_ms": latency_ms,
            }
        )

    return ExperimentReport(
        experiment_id="E3",
        name="Retrieval Strategy Comparison (BM25 vs Dense vs Hybrid RRF vs Rerank)",
        model_name=settings.GEMINI_EMBEDDING_MODEL,
        configuration={"k": k, "cases": len(DEFAULT_BENCHMARK_CASES)},
        variants=variants,
    )


async def run_workflow_experiment(experiment_id: ExperimentId) -> ExperimentReport:
    """Execute reproducible benchmark experiments E1–E5 against actual graph execution."""
    if experiment_id == "E3":
        report = await run_retrieval_comparison(k=2)
        _EVAL_HISTORY.insert(0, report)
        return report

    settings = get_settings()
    variants: list[dict[str, Any]] = []

    if experiment_id == "E1":
        # Single-pass minimal vs Full 9-Agent Multi-Agent Workflow
        configs = [
            ("single_pass_minimal", {"max_iterations": 1, "enable_iterative_discovery": False}),
            ("multi_agent_9_stage", {"max_iterations": 2, "enable_iterative_discovery": False}),
        ]
        name = "E1: Single-Pass Baseline vs 9-Agent Workflow"
    elif experiment_id == "E2":
        configs = [
            ("linear_1_pass", {"max_iterations": 1, "enable_iterative_discovery": False}),
            ("conditional_langgraph", {"max_iterations": 2, "enable_iterative_discovery": False}),
        ]
        name = "E2: Linear vs Conditional LangGraph Workflow"
    elif experiment_id == "E4":
        configs = [
            ("verification_disabled_baseline", {"skip_audit": True}),
            ("verification_and_citation_audit_enabled", {"skip_audit": False}),
        ]
        name = "E4: Evidence Verification Enabled vs Disabled"
    else:  # E5
        configs = [
            ("one_pass_research", {"max_iterations": 1, "enable_iterative_discovery": False}),
            ("bounded_iterative_research", {"max_iterations": 2, "enable_iterative_discovery": False}),
        ]
        name = "E5: One-Pass vs Bounded Iterative Research"

    for label, cfg in configs:
        t0 = time.perf_counter()
        total_claims = 0
        supported = 0
        audit_scores: list[float] = []
        failures = 0
        total_requests = 0
        total_tokens = 0

        for case in DEFAULT_BENCHMARK_CASES:
            rid = f"eval-{experiment_id}-{label}-{case.case_key}"
            state = run_manager.build_initial_state(
                run_id=rid,
                question=case.question,
                papers=case.papers,
                passages=case.passages,
                max_iterations=int(cfg.get("max_iterations", 1)),
                enable_iterative_discovery=bool(cfg.get("enable_iterative_discovery", False)),
            )
            res = await research_graph.ainvoke(state)
            if res.get("status") != "completed":
                failures += 1
            claims = res.get("claims") or []
            total_claims += len(claims)
            supported += sum(
                1 for c in claims if c.get("verification_status") in {"supported", "partially_supported"}
            )
            if not cfg.get("skip_audit"):
                audit = audit_citations_and_provenance(
                    papers=case.papers,
                    passages=case.passages,
                    claims=claims,
                    evidence=res.get("claim_evidence") or [],
                    citations=res.get("citations") or [],
                )
                audit_scores.append(audit.audit_score)
            else:
                audit_scores.append(0.0)

            usage = gemini_client.usage_tracker.get_run_summary(rid)
            total_requests += usage.requests
            total_tokens += usage.total_tokens

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        variants.append(
            {
                "variant": label,
                "claims_extracted": total_claims,
                "supported_claim_rate": round(supported / max(1, total_claims), 4),
                "citation_correctness": round(sum(audit_scores) / max(1, len(audit_scores)), 4),
                "latency_ms": latency_ms,
                "gemini_requests": total_requests,
                "gemini_tokens": total_tokens,
                "failure_rate": round(failures / max(1, len(DEFAULT_BENCHMARK_CASES)), 4),
            }
        )

    report = ExperimentReport(
        experiment_id=experiment_id,
        name=name,
        model_name=settings.GEMINI_MODEL if gemini_client.is_configured else "deterministic-offline",
        configuration={"cases": len(DEFAULT_BENCHMARK_CASES)},
        variants=variants,
    )
    _EVAL_HISTORY.insert(0, report)
    return report


def list_evaluation_runs() -> list[ExperimentReport]:
    return list(_EVAL_HISTORY)


def clear_evaluation_history() -> None:
    _EVAL_HISTORY.clear()
