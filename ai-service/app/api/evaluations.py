"""Evaluation & Benchmarking API Router (Experiments E1–E5)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.evaluation.dataset import DATASET_VERSION, DEFAULT_BENCHMARK_CASES
from app.evaluation.runner import (
    ExperimentId,
    ExperimentReport,
    list_evaluation_runs,
    run_workflow_experiment,
)

router = APIRouter(prefix="/api/v1/evaluations", tags=["Evaluations"])


class RunExperimentRequest(BaseModel):
    experiment_id: ExperimentId = "E3"


@router.get("/dataset")
async def get_benchmark_dataset():
    """List benchmark dataset cases and version metadata."""
    return {
        "dataset_version": DATASET_VERSION,
        "count": len(DEFAULT_BENCHMARK_CASES),
        "cases": [
            {
                "case_key": c.case_key,
                "question": c.question,
                "papers_count": len(c.papers),
                "passages_count": len(c.passages),
                "has_contradiction": c.has_contradiction,
            }
            for c in DEFAULT_BENCHMARK_CASES
        ],
    }


@router.post("/run", response_model=ExperimentReport)
async def execute_evaluation(payload: RunExperimentRequest) -> ExperimentReport:
    """Execute a reproducible E1–E5 benchmark experiment and return actual measured metrics."""
    return await run_workflow_experiment(payload.experiment_id)


@router.get("/runs", response_model=list[ExperimentReport])
async def get_evaluation_runs() -> list[ExperimentReport]:
    """Return all evaluation experiment runs executed in this session."""
    return list_evaluation_runs()
