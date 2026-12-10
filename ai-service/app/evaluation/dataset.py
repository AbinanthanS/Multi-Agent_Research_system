"""Reproducible Scientific Benchmark Dataset for ResearchOS (v1.0.0).

Contains human-curated ground-truth research questions, candidate papers,
passages, relevant passage IDs, expected claims, and contradiction labels.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

DATASET_VERSION = "v1.0.0"


class BenchmarkCaseData(BaseModel):
    case_key: str
    question: str
    papers: list[dict[str, Any]]
    passages: list[dict[str, Any]]
    relevant_passage_ids: list[str]
    query_embedding: list[float]
    expected_claims: list[dict[str, Any]]
    has_contradiction: bool = False


def _vec(primary: int, secondary: int | None = None, dims: int = 768) -> list[float]:
    """Create deterministic unit-normalized synthetic embedding vector for offline retrieval eval."""
    v = [0.0] * dims
    if secondary is not None:
        v[primary] = 0.8
        v[secondary] = 0.6
    else:
        v[primary] = 1.0
    return v


DEFAULT_BENCHMARK_CASES: list[BenchmarkCaseData] = [
    BenchmarkCaseData(
        case_key="bench-hybrid-rag",
        question="How does hybrid RAG with reciprocal rank fusion affect scientific claim verification recall?",
        papers=[
            {
                "id": "b1-paper-1",
                "title": "Reciprocal Rank Fusion for Scientific Fact Verification",
                "authors": ["Chen et al."],
                "published_year": 2024,
                "doi": "10.1000/bench.rag.2024",
                "url": "https://arxiv.org/abs/2401.10001",
            },
            {
                "id": "b1-paper-2",
                "title": "Limits of Dense Retrieval on Rare Scientific Terminology",
                "authors": ["Patel et al."],
                "published_year": 2023,
                "doi": "10.1000/bench.dense.2023",
                "url": "https://arxiv.org/abs/2305.20002",
            },
        ],
        passages=[
            {
                "id": "b1-p1",
                "paper_id": "b1-paper-1",
                "passage_index": 0,
                "text": "Combining BM25 lexical matching with dense embeddings via Reciprocal Rank Fusion improved Recall@5 by 18.4% on SciFact.",
                "page_number": 4,
                "section": "Results",
                "published_year": 2024,
                "embedding": _vec(0, 1),
            },
            {
                "id": "b1-p2",
                "paper_id": "b1-paper-2",
                "passage_index": 0,
                "text": "Pure dense bi-encoders frequently miss exact chemical formulas and rare gene identifiers without sparse lexical signals.",
                "page_number": 2,
                "section": "Limitations",
                "published_year": 2023,
                "embedding": _vec(0, 2),
            },
            {
                "id": "b1-p3",
                "paper_id": "b1-paper-2",
                "passage_index": 1,
                "text": "Standard tokenization pipelines lowercase ASCII punctuation before building inverted index tables.",
                "page_number": 6,
                "section": "References",
                "published_year": 2023,
                "embedding": _vec(10),
            },
        ],
        relevant_passage_ids=["b1-p1", "b1-p2"],
        query_embedding=_vec(0, 1),
        expected_claims=[
            {
                "claim_text": "Hybrid RRF improves Recall@5 on SciFact by 18.4% over single-stage retrieval.",
                "expected_status": "supported",
            }
        ],
        has_contradiction=False,
    ),
    BenchmarkCaseData(
        case_key="bench-attention-scaling",
        question="Does standard self-attention scale linearly or quadratically with sequence length?",
        papers=[
            {
                "id": "b2-paper-1",
                "title": "Attention Is All You Need",
                "authors": ["Vaswani et al."],
                "published_year": 2017,
                "doi": "10.1000/bench.attn.2017",
                "url": "https://arxiv.org/abs/1706.03762",
            },
            {
                "id": "b2-paper-2",
                "title": "Linear-Complexity Kernelized Attention Approximations",
                "authors": ["Choromanski et al."],
                "published_year": 2021,
                "doi": "10.1000/bench.performer.2021",
                "url": "https://arxiv.org/abs/2009.14794",
            },
        ],
        passages=[
            {
                "id": "b2-p1",
                "paper_id": "b2-paper-1",
                "passage_index": 0,
                "text": "Standard full self-attention exhibits quadratic O(n^2) time and memory complexity with sequence length n.",
                "page_number": 3,
                "section": "Results",
                "published_year": 2017,
                "embedding": _vec(3, 4),
            },
            {
                "id": "b2-p2",
                "paper_id": "b2-paper-2",
                "passage_index": 0,
                "text": "Performer approximates softmax attention via random features to achieve linear O(n) scaling, contradicting claims that all attention variants require quadratic memory.",
                "page_number": 1,
                "section": "Abstract",
                "published_year": 2021,
                "embedding": _vec(3, 5),
            },
            {
                "id": "b2-p3",
                "paper_id": "b2-paper-1",
                "passage_index": 1,
                "text": "We thank the anonymous reviewers for their helpful feedback on dataset formatting.",
                "page_number": 9,
                "section": "References",
                "published_year": 2017,
                "embedding": _vec(15),
            },
        ],
        relevant_passage_ids=["b2-p1", "b2-p2"],
        query_embedding=_vec(3, 4),
        expected_claims=[
            {
                "claim_text": "Full self-attention scales quadratically O(n^2) while kernelized approximations achieve linear O(n) scaling.",
                "expected_status": "supported",
            }
        ],
        has_contradiction=True,
    ),
]
