"""Unit and integration tests for Phase 9: Reproducible Evaluation & Benchmarking (E1–E5)."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.evaluation.metrics import (
    mean_reciprocal_rank,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)
from app.evaluation.runner import clear_evaluation_history, run_retrieval_comparison
from app.main import app


def test_retrieval_metrics_calculations():
    """Verify Recall@K, Precision@K, MRR, and nDCG@K formulas."""
    retrieved = ["p2", "p1", "p3"]
    relevant = {"p1", "p4"}

    assert recall_at_k(retrieved, relevant, k=2) == 0.5
    assert precision_at_k(retrieved, relevant, k=2) == 0.5
    assert mean_reciprocal_rank(retrieved, relevant) == 0.5
    assert 0.0 < ndcg_at_k(retrieved, relevant, k=2) < 1.0


@pytest.mark.asyncio
async def test_e3_retrieval_comparison_experiment():
    """Verify E3 compares bm25, dense, hybrid, and hybrid_rerank reproducibly."""
    report = await run_retrieval_comparison(k=2)
    assert report.experiment_id == "E3"
    variants = {v["variant"]: v for v in report.variants}
    assert set(variants.keys()) == {"bm25", "dense", "hybrid", "hybrid_rerank"}
    assert variants["hybrid_rerank"]["recall_at_k"] >= variants["bm25"]["recall_at_k"]


@pytest.mark.asyncio
async def test_evaluations_api_endpoints():
    """Verify GET /dataset, POST /run, and GET /runs endpoints."""
    clear_evaluation_history()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        ds_resp = await client.get("/api/v1/evaluations/dataset")
        assert ds_resp.status_code == 200
        assert ds_resp.json()["count"] >= 2

        for exp_id in ("E3", "E1"):
            run_resp = await client.post("/api/v1/evaluations/run", json={"experiment_id": exp_id})
            assert run_resp.status_code == 200
            data = run_resp.json()
            assert data["experiment_id"] == exp_id
            assert len(data["variants"]) == (4 if exp_id == "E3" else 2)

        list_resp = await client.get("/api/v1/evaluations/runs")
        assert list_resp.status_code == 200
        assert len(list_resp.json()) == 2
