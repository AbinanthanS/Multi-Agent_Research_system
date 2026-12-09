"""Nine Specialized ResearchOS Agents with Pydantic Schemas and Telemetry.

Each specialist owns a distinct responsibility in the scientific research lifecycle:
1. Research Director      — objective scoping, budget & termination control
2. Research Planner       — sub-questions, dimensions, search queries
3. Literature Discovery   — multi-provider search & deduplication
4. Document Intelligence  — PDF ingestion, methodology/dataset/limitation extraction
5. Evidence Retrieval     — centralized hybrid RAG (BM25 + Dense + RRF + Rerank)
6. Scientific Reasoning   — atomic claim extraction & hypothesis generation
7. Evidence Verification  — 5-status verification & provenance linking
8. Research Gap Analyst   — methodological, contradiction, & retrieval gap analysis
9. Reviewer & Synthesizer — quality gate, citation audit, & structured report
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any, TypeVar

from pydantic import BaseModel

from app.core.errors import GeminiError
from app.llm.gemini_client import gemini_client
from app.llm.prompts import prompt_registry, wrap_untrusted_evidence
from app.providers.discovery import DiscoveryFilters, discover_papers, paper_identity
from app.schemas.agents import (
    AgentExecutionRecord,
    DirectorPlan,
    DocumentIntelligenceOutput,
    GapAnalysisOutput,
    PlannerOutput,
    ReasoningOutput,
    ReviewerAssessment,
    VerificationOutput,
    WorkflowEventRecord,
)
from app.services.ingestion import ingest_papers
from app.services.retrieval import retrieve_evidence

logger = logging.getLogger("research_os.agents.specialists")

T = TypeVar("T", bound=BaseModel)


# ──────────────────────────────────────────────────────────────────────────────
# Shared Execution & Telemetry Helpers
# ──────────────────────────────────────────────────────────────────────────────


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"\b[a-zA-Z0-9]{3,}\b", text.lower()))


def _lexical_overlap(tokens_a: set[str], text_b: str) -> float:
    tokens_b = _tokenize(text_b)
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a.intersection(tokens_b)) / (len(tokens_a) + 1.0)


def _record_step(
    state: dict[str, Any],
    *,
    agent_name: str,
    status: str,
    started_at: datetime,
    duration_ms: float,
    prompt_name: str | None = None,
    prompt_version: str | None = None,
    tokens_in: int = 0,
    tokens_out: int = 0,
    summary: str | None = None,
    error: str | None = None,
    event_type: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    iteration = int(state.get("iteration", 0))
    exec_rec = AgentExecutionRecord(
        agent_name=agent_name,
        iteration=iteration,
        status=status,  # type: ignore[arg-type]
        started_at=started_at,
        completed_at=datetime.now(UTC),
        duration_ms=round(duration_ms, 2),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        prompt_name=prompt_name,
        prompt_version=prompt_version,
        summary=summary,
        error=error,
    ).model_dump(mode="json")

    event_rec = WorkflowEventRecord(
        iteration=iteration,
        agent_name=agent_name,
        event_type=event_type or status,
        message=error or summary or f"{agent_name} {status}",
    ).model_dump(mode="json")

    executions = list(state.get("agent_executions") or []) + [exec_rec]
    events = list(state.get("workflow_events") or []) + [event_rec]
    return executions, events


def _should_halt(state: dict[str, Any]) -> str | None:
    if state.get("cancelled"):
        return "Workflow cancelled by user."
    if state.get("status") == "failed":
        return "Workflow already in failed state."
    max_execs = int(state.get("max_agent_executions", 45))
    if len(state.get("agent_executions") or []) >= max_execs:
        return f"Max agent executions limit ({max_execs}) reached."
    return None


async def _run_structured_agent(
    *,
    prompt_name: str,
    prompt_vars: dict[str, Any],
    schema: type[T],
    run_id: str | None,
    agent_name: str,
    strict_llm: bool = False,
) -> tuple[T | None, str, int, int, str | None]:
    """Call centralized Gemini structured output if configured; returns (parsed, version, in_tok, out_tok, err)."""
    tpl = prompt_registry.get(prompt_name)
    if not gemini_client.is_configured:
        return None, tpl.version, 0, 0, None

    rendered = tpl.render(**prompt_vars)
    try:
        res = await gemini_client.generate_structured(
            rendered,
            schema,
            system_instruction=tpl.system_instruction,
            run_id=run_id,
            agent_name=agent_name,
            prompt_name=tpl.name,
            prompt_version=tpl.version,
        )
        return (
            res.parsed,  # type: ignore[return-value]
            tpl.version,
            res.usage.input_tokens,
            res.usage.output_tokens,
            None,
        )
    except GeminiError as exc:
        logger.warning("Agent %s Gemini error: %s", agent_name, exc)
        if strict_llm:
            raise
        return None, tpl.version, 0, 0, str(exc)


async def _run_node(
    state: dict[str, Any],
    agent_name: str,
    handler: Callable[[], Coroutine[Any, Any, tuple[dict[str, Any], str, str | None, str | None, int, int]]],
) -> dict[str, Any]:
    """Execute an agent node with cancellation/budget checks, error handling, and telemetry."""
    halt_reason = _should_halt(state)
    started_at = datetime.now(UTC)
    if halt_reason:
        executions, events = _record_step(
            state,
            agent_name=agent_name,
            status="skipped",
            started_at=started_at,
            duration_ms=0.0,
            summary=halt_reason,
            event_type="cancelled" if state.get("cancelled") else "skipped",
        )
        return {
            "agent_executions": executions,
            "workflow_events": events,
            "status": "cancelled" if state.get("cancelled") else state.get("status", "failed"),
        }

    t0 = time.perf_counter()
    try:
        updates, summary, p_name, p_ver, tok_in, tok_out = await handler()
        elapsed = (time.perf_counter() - t0) * 1000.0
        executions, events = _record_step(
            state,
            agent_name=agent_name,
            status="completed",
            started_at=started_at,
            duration_ms=elapsed,
            prompt_name=p_name,
            prompt_version=p_ver,
            tokens_in=tok_in,
            tokens_out=tok_out,
            summary=summary,
        )
        return {**updates, "agent_executions": executions, "workflow_events": events}
    except Exception as exc:
        elapsed = (time.perf_counter() - t0) * 1000.0
        logger.error("Agent %s failed: %s", agent_name, exc)
        executions, events = _record_step(
            state,
            agent_name=agent_name,
            status="failed",
            started_at=started_at,
            duration_ms=elapsed,
            error=str(exc),
        )
        errors = list(state.get("errors") or []) + [f"{agent_name}: {exc}"]
        return {
            "agent_executions": executions,
            "workflow_events": events,
            "errors": errors,
            "status": "failed",
        }


# ──────────────────────────────────────────────────────────────────────────────
# 1. Research Director Agent
# ──────────────────────────────────────────────────────────────────────────────


async def research_director_node(state: dict[str, Any]) -> dict[str, Any]:
    """Understand objective, set scope, and configure bounded iteration limits."""

    async def _run():
        question = state["question"]
        max_iter = int(state.get("max_iterations", 2))
        run_id = state.get("run_id")
        strict = bool(state.get("strict_llm", False))

        parsed, p_ver, t_in, t_out, _ = await _run_structured_agent(
            prompt_name="director_scoping",
            prompt_vars={"question": question, "max_iterations": max_iter},
            schema=DirectorPlan,
            run_id=run_id,
            agent_name="research_director",
            strict_llm=strict,
        )

        if isinstance(parsed, DirectorPlan):
            plan = parsed.model_dump()
            plan["max_iterations"] = min(max_iter, parsed.max_iterations)
        else:
            plan = DirectorPlan(
                objective_summary=f"Systematic evidence-based investigation of: {question}",
                scope_boundaries="Peer-reviewed literature and preprints across arXiv, Semantic Scholar, OpenAlex.",
                max_iterations=max_iter,
                min_papers_required=max(1, min(3, int(state.get("max_papers", 10)))),
                min_claims_required=2,
                status_decision="proceed",
            ).model_dump()

        return (
            {
                "director_plan": plan,
                "max_iterations": plan["max_iterations"],
                "status": "running",
            },
            f"Scoped objective with max_iterations={plan['max_iterations']}",
            "director_scoping",
            p_ver,
            t_in,
            t_out,
        )

    return await _run_node(state, "research_director", _run)


# ──────────────────────────────────────────────────────────────────────────────
# 2. Research Planner Agent
# ──────────────────────────────────────────────────────────────────────────────


async def research_planner_node(state: dict[str, Any]) -> dict[str, Any]:
    """Decompose the research question into sub-questions, dimensions, and search queries."""

    async def _run():
        question = state["question"]
        director_plan = state.get("director_plan") or {}
        scope = director_plan.get("scope_boundaries", "Peer-reviewed scientific literature")
        run_id = state.get("run_id")
        strict = bool(state.get("strict_llm", False))

        parsed, p_ver, t_in, t_out, _ = await _run_structured_agent(
            prompt_name="planner_subqueries",
            prompt_vars={"question": question, "scope_boundaries": scope},
            schema=PlannerOutput,
            run_id=run_id,
            agent_name="research_planner",
            strict_llm=strict,
        )

        if isinstance(parsed, PlannerOutput) and parsed.sub_questions:
            sub_queries = parsed.sub_questions[:4]
            plan_dict = parsed.model_dump()
        else:
            tokens = [t for t in _tokenize(question) if len(t) > 3]
            topic = " ".join(tokens[:4]) if tokens else "scientific domain"
            sub_queries = [
                f"{topic} core architectures and theoretical methodologies",
                f"{topic} empirical benchmarks performance and efficiency",
                f"{topic} limitations trade-offs and failure modes",
                f"{topic} emerging frontiers and open research questions",
            ]
            plan_dict = PlannerOutput(
                sub_questions=sub_queries,
                research_dimensions=["theory", "benchmarks", "limitations", "future_work"],
                search_queries=[question, f"{topic} empirical evaluation"],
                evidence_requirements=["peer-reviewed results", "quantitative benchmarks", "limitations"],
            ).model_dump()

        return (
            {"sub_queries": sub_queries, "planner_output": plan_dict},
            f"Generated {len(sub_queries)} investigative sub-questions",
            "planner_subqueries",
            p_ver,
            t_in,
            t_out,
        )

    return await _run_node(state, "research_planner", _run)


# ──────────────────────────────────────────────────────────────────────────────
# 3. Literature Discovery Agent
# ──────────────────────────────────────────────────────────────────────────────


async def literature_discovery_node(state: dict[str, Any]) -> dict[str, Any]:
    """Discover, normalize, deduplicate, and rank papers across academic providers."""

    async def _run():
        existing_papers = list(state.get("papers") or [])
        iteration = int(state.get("iteration", 0))
        max_papers = int(state.get("max_papers", 15))
        follow_ups = list(state.get("follow_up_queries") or [])

        # On iteration 0, reuse caller-supplied papers if already present (stateless/API mode)
        if iteration == 0 and existing_papers:
            return (
                {"papers": existing_papers[:max_papers]},
                f"Using {min(len(existing_papers), max_papers)} pre-supplied papers",
                None,
                None,
                0,
                0,
            )

        filters_raw = state.get("filters") or {}
        query = follow_ups[0] if (iteration > 0 and follow_ups) else state["question"]
        filters = DiscoveryFilters(
            domain=filters_raw.get("domain"),
            year_from=filters_raw.get("year_from") or filters_raw.get("yearFrom"),
            year_to=filters_raw.get("year_to") or filters_raw.get("yearTo"),
            max_papers=max_papers,
        )

        discovery_res = await discover_papers(query, filters=filters)
        seen = {paper_identity(p) for p in existing_papers}
        added = 0
        merged = list(existing_papers)
        for p in discovery_res.papers:
            p_dict = p.model_dump()
            p_dict["id"] = p_dict.get("id") or str(
                uuid.uuid5(uuid.NAMESPACE_URL, paper_identity(p_dict))
            )
            ident = paper_identity(p_dict)
            if ident not in seen and len(merged) < max_papers:
                seen.add(ident)
                merged.append(p_dict)
                added += 1

        return (
            {"papers": merged},
            f"Discovered {added} new papers (total={len(merged)}) for '{query[:50]}'",
            None,
            None,
            0,
            0,
        )

    return await _run_node(state, "literature_discovery", _run)


# ──────────────────────────────────────────────────────────────────────────────
# 4. Document Intelligence Agent
# ──────────────────────────────────────────────────────────────────────────────


async def document_intelligence_node(state: dict[str, Any]) -> dict[str, Any]:
    """Ingest PDFs/abstracts into passages and extract methodologies, datasets, and limitations."""

    async def _run():
        papers = list(state.get("papers") or [])
        existing_passages = list(state.get("passages") or [])
        run_id = state.get("run_id")
        max_docs = int(state.get("max_documents", 5))
        strict = bool(state.get("strict_llm", False))

        # Ingest papers that don't yet have passages
        covered_paper_ids = {str(p.get("paper_id")) for p in existing_passages if p.get("paper_id")}
        uncovered_papers = [
            p for p in papers if str(p.get("id") or "") not in covered_paper_ids
        ]

        extraction_failures: list[str] = []
        if uncovered_papers:
            ingested = await ingest_papers(
                uncovered_papers,
                run_id=run_id,
                max_pdf_papers=max_docs,
                generate_embeddings=gemini_client.is_configured,
            )
            existing_passages.extend(ingested.passages)
            for st in ingested.statuses:
                if st.error:
                    extraction_failures.append(f"{st.title}: {st.error}")

        passages_preview = "\n".join(
            wrap_untrusted_evidence(p["text"][:350], label=f"P{i}_{p.get('section', 'Body')}")
            for i, p in enumerate(existing_passages[:8])
        )

        parsed, p_ver, t_in, t_out, _ = await _run_structured_agent(
            prompt_name="document_intelligence",
            prompt_vars={"question": state["question"], "passages_block": passages_preview or "No passages."},
            schema=DocumentIntelligenceOutput,
            run_id=run_id,
            agent_name="document_intelligence",
            strict_llm=strict,
        )

        if isinstance(parsed, DocumentIntelligenceOutput):
            methodologies = parsed.methodologies
            datasets_and_metrics = parsed.datasets_and_metrics
            limitations = parsed.limitations
            extraction_failures.extend(parsed.extraction_failures)
        else:
            # Deterministic structural extraction from section names & sentences
            methodologies = [
                p["text"][:160].replace("\n", " ")
                for p in existing_passages
                if (p.get("section") or "").lower() in {"methodology", "methods", "architecture", "abstract"}
            ][:4]
            datasets_and_metrics = [
                p["text"][:160].replace("\n", " ")
                for p in existing_passages
                if any(k in p["text"].lower() for k in ("benchmark", "dataset", "accuracy", "recall", "f1", "latency"))
            ][:4]
            limitations = [
                p["text"][:160].replace("\n", " ")
                for p in existing_passages
                if any(k in p["text"].lower() for k in ("limitation", "quadratic", "bottleneck", "fail", "drawback"))
            ][:4]

        return (
            {
                "passages": existing_passages,
                "methodologies": methodologies,
                "datasets_and_metrics": datasets_and_metrics,
                "limitations": limitations,
                "extraction_failures": extraction_failures,
            },
            f"Indexed {len(existing_passages)} passages; extracted {len(methodologies)} methodologies",
            "document_intelligence",
            p_ver,
            t_in,
            t_out,
        )

    return await _run_node(state, "document_intelligence", _run)


# ──────────────────────────────────────────────────────────────────────────────
# 5. Evidence Retrieval Agent
# ──────────────────────────────────────────────────────────────────────────────


async def evidence_retrieval_node(state: dict[str, Any]) -> dict[str, Any]:
    """Execute centralized hybrid RAG retrieval for each sub-question concurrently."""

    async def _run():
        sub_queries = list(state.get("sub_queries") or [state["question"]])
        passages = list(state.get("passages") or [])
        run_id = state.get("run_id")

        if not passages:
            return (
                {"retrieved_contexts": {}},
                "No passages available for retrieval",
                None,
                None,
                0,
                0,
            )

        async def _search_one(q: str) -> tuple[str, list[dict[str, Any]]]:
            hits = await retrieve_evidence(
                q,
                run_id=run_id,
                passages=passages,
                mode="hybrid_rerank",
                top_k=4,
            )
            if not hits:
                # Fallback to top passages if lexical overlap was zero
                hits_dicts = [
                    {
                        "id": str(p["id"]),
                        "paper_id": str(p.get("paper_id") or ""),
                        "text": p["text"],
                        "page_number": p.get("page_number"),
                        "section": p.get("section"),
                        "score": 0.1,
                    }
                    for p in passages[:2]
                ]
                return q, hits_dicts
            return q, [h.model_dump() for h in hits]

        pairs = await asyncio.gather(*[_search_one(q) for q in sub_queries])
        retrieved_contexts = dict(pairs)
        total_hits = sum(len(v) for v in retrieved_contexts.values())

        return (
            {"retrieved_contexts": retrieved_contexts},
            f"Retrieved {total_hits} ranked evidence passages across {len(sub_queries)} sub-questions",
            None,
            None,
            0,
            0,
        )

    return await _run_node(state, "evidence_retrieval", _run)


# ──────────────────────────────────────────────────────────────────────────────
# 6. Scientific Reasoning Agent
# ──────────────────────────────────────────────────────────────────────────────


async def scientific_reasoning_node(state: dict[str, Any]) -> dict[str, Any]:
    """Extract atomic claims, distinguish empirical findings vs hypotheses, link passages."""

    async def _run():
        question = state["question"]
        passages = list(state.get("passages") or [])
        sub_queries = list(state.get("sub_queries") or [question])
        contexts = state.get("retrieved_contexts") or {}
        run_id = state.get("run_id")
        strict = bool(state.get("strict_llm", False))

        if not passages:
            return (
                {
                    "claims": [],
                    "hypotheses": [],
                },
                "No passages available to extract claims",
                None,
                None,
                0,
                0,
            )

        # Deduplicate top retrieved passages across sub-questions while preserving order
        candidate_passages: list[dict[str, Any]] = []
        seen_pids: set[str] = set()
        for q in sub_queries:
            for p in contexts.get(q, [])[:2]:
                pid = str(p["id"])
                if pid not in seen_pids:
                    seen_pids.add(pid)
                    candidate_passages.append(p)
        if not candidate_passages:
            candidate_passages = passages[:4]

        passages_block = "\n\n".join(
            f"[{idx}] ({p.get('section', 'General')}, p.{p.get('page_number', 1)}):\n"
            + wrap_untrusted_evidence(p["text"][:450], label=f"P{idx}")
            for idx, p in enumerate(candidate_passages[:10])
        )

        parsed, p_ver, t_in, t_out, _ = await _run_structured_agent(
            prompt_name="scientific_claim_extraction",
            prompt_vars={"question": question, "passages_block": passages_block},
            schema=ReasoningOutput,
            run_id=run_id,
            agent_name="scientific_reasoning",
            strict_llm=strict,
        )

        claims: list[dict[str, Any]] = []
        hypotheses: list[str] = []

        if isinstance(parsed, ReasoningOutput) and parsed.claims:
            hypotheses = list(parsed.hypotheses)
            for item in parsed.claims:
                linked_pids = [
                    str(candidate_passages[i]["id"])
                    for i in item.passage_indices
                    if 0 <= i < len(candidate_passages)
                ]
                if not linked_pids and candidate_passages:
                    linked_pids = [str(candidate_passages[0]["id"])]
                claims.append(
                    {
                        "id": str(uuid.uuid4()),
                        "claim_text": item.claim_text[:500],
                        "claim_type": item.claim_type,
                        "is_empirical": item.is_empirical,
                        "hypothesis": item.hypothesis,
                        "verification_status": "unverified",
                        "confidence": 0.82,
                        "passage_ids": linked_pids,
                    }
                )
        else:
            claim_types = ["finding", "methodology", "limitation", "implication"]
            for idx, q in enumerate(sub_queries):
                top_for_q = contexts.get(q) or candidate_passages[:2]
                best = top_for_q[0]
                snippet = best["text"][:160].replace("\n", " ").strip()
                if snippet and not snippet.endswith("."):
                    snippet += "."
                ctype = claim_types[idx % len(claim_types)]
                claims.append(
                    {
                        "id": str(uuid.uuid4()),
                        "claim_text": f"Evidence on {q.split()[0].lower()}: {snippet}",
                        "claim_type": ctype,
                        "is_empirical": ctype in {"finding", "methodology"},
                        "hypothesis": None,
                        "verification_status": "unverified",
                        "confidence": 0.80,
                        "passage_ids": [str(p["id"]) for p in top_for_q[:2]],
                    }
                )
            hypotheses = [
                f"Combining multi-source evidence on '{question[:80]}' reduces single-paper bias."
            ]

        return (
            {"claims": claims, "hypotheses": hypotheses},
            f"Extracted {len(claims)} atomic claims and {len(hypotheses)} hypotheses",
            "scientific_claim_extraction",
            p_ver,
            t_in,
            t_out,
        )

    return await _run_node(state, "scientific_reasoning", _run)


# ──────────────────────────────────────────────────────────────────────────────
# 7. Evidence Verification Agent
# ──────────────────────────────────────────────────────────────────────────────


async def evidence_verification_node(state: dict[str, Any]) -> dict[str, Any]:
    """Verify every claim against linked passages using the 5 allowed verification statuses."""

    async def _run():
        claims = list(state.get("claims") or [])
        passages_by_id = {str(p["id"]): p for p in (state.get("passages") or [])}
        run_id = state.get("run_id")
        strict = bool(state.get("strict_llm", False))

        pairs: list[tuple[dict[str, Any], dict[str, Any], float]] = []
        updated_claims: list[dict[str, Any]] = []

        for claim in claims:
            linked = [
                passages_by_id[str(pid)]
                for pid in claim.get("passage_ids", [])
                if str(pid) in passages_by_id
            ]
            if not linked:
                updated_claims.append(
                    {
                        **claim,
                        "verification_status": "insufficient_evidence",
                        "confidence": 0.35,
                    }
                )
                continue

            c_tokens = _tokenize(claim["claim_text"])
            best_overlap = 0.0
            for p in linked:
                ov = _lexical_overlap(c_tokens, p["text"])
                best_overlap = max(best_overlap, ov)
                pairs.append((claim, p, ov))

            conf = round(min(0.96, max(0.60, 0.65 + (best_overlap * 0.5))), 2)
            updated_claims.append({**claim, "confidence": conf})

        if not pairs:
            return (
                {
                    "claims": updated_claims,
                    "claim_evidence": [],
                    "uncertainty_notes": ["No passage links available to verify claims."],
                },
                "No claim-passage pairs to verify",
                None,
                None,
                0,
                0,
            )

        claims_block = "\n\n".join(
            f"PAIR {i}:\n  Claim: {c['claim_text'][:220]}\n  Passage: "
            + wrap_untrusted_evidence(p["text"][:320], label=f"pair_{i}")
            for i, (c, p, _) in enumerate(pairs)
        )

        parsed, p_ver, t_in, t_out, _ = await _run_structured_agent(
            prompt_name="evidence_verification",
            prompt_vars={"question": state["question"], "claims_block": claims_block},
            schema=VerificationOutput,
            run_id=run_id,
            agent_name="evidence_verification",
            strict_llm=strict,
        )

        assessment_map: dict[int, Any] = {}
        uncertainty_notes: list[str] = []
        if isinstance(parsed, VerificationOutput):
            for item in parsed.assessments:
                assessment_map[item.pair_index] = item
            uncertainty_notes = list(parsed.uncertainty_notes)

        evidences: list[dict[str, Any]] = []
        claim_statuses: dict[str, list[str]] = {}

        for idx, (claim, p, overlap) in enumerate(pairs):
            assessed = assessment_map.get(idx)
            if assessed is not None:
                support_type = assessed.support_type
                v_status = assessed.verification_status
                explanation = assessed.explanation
            else:
                support_type = "supporting" if overlap > 0.12 else "contextual"
                v_status = "supported" if overlap > 0.18 else "partially_supported"
                pg = p.get("page_number", 1)
                sec = p.get("section", "General")
                explanation = f"Passage (Page {pg}, {sec}): {p['text'][:140].replace(chr(10), ' ')}..."

            cid = str(claim["id"])
            claim_statuses.setdefault(cid, []).append(v_status)
            evidences.append(
                {
                    "claim_id": cid,
                    "passage_id": str(p["id"]),
                    "support_type": support_type,
                    "explanation": explanation,
                }
            )

        # Derive deterministic claim verification_status from linked evidence statuses
        final_claims: list[dict[str, Any]] = []
        for c in updated_claims:
            cid = str(c["id"])
            statuses = claim_statuses.get(cid, [])
            if not statuses:
                final_status = c.get("verification_status", "insufficient_evidence")
            elif "contradicted" in statuses and "supported" not in statuses:
                final_status = "contradicted"
            elif "contradicted" in statuses and "supported" in statuses:
                final_status = "partially_supported"
            elif "supported" in statuses:
                final_status = "supported"
            elif "partially_supported" in statuses:
                final_status = "partially_supported"
            else:
                final_status = "insufficient_evidence"
            final_claims.append({**c, "verification_status": final_status})

        return (
            {
                "claims": final_claims,
                "claim_evidence": evidences,
                "uncertainty_notes": uncertainty_notes,
            },
            f"Verified {len(final_claims)} claims across {len(evidences)} evidence links",
            "evidence_verification",
            p_ver,
            t_in,
            t_out,
        )

    return await _run_node(state, "evidence_verification", _run)


# ──────────────────────────────────────────────────────────────────────────────
# 8. Research Gap Analyst Agent
# ──────────────────────────────────────────────────────────────────────────────


async def gap_analysis_node(state: dict[str, Any]) -> dict[str, Any]:
    """Identify methodological weaknesses, contradictions, and retrieval gaps."""

    async def _run():
        question = state["question"]
        papers = list(state.get("papers") or [])
        claims = list(state.get("claims") or [])
        run_id = state.get("run_id")
        strict = bool(state.get("strict_llm", False))

        claims_summary = "\n".join(
            f"- [{c.get('verification_status', 'unverified')}] {c['claim_text']}"
            for c in claims
        ) or "No claims extracted yet."

        parsed, p_ver, t_in, t_out, _ = await _run_structured_agent(
            prompt_name="gap_analysis",
            prompt_vars={
                "question": question,
                "paper_count": len(papers),
                "claims_block": claims_summary,
            },
            schema=GapAnalysisOutput,
            run_id=run_id,
            agent_name="gap_analyst",
            strict_llm=strict,
        )

        if isinstance(parsed, GapAnalysisOutput) and parsed.gaps:
            gaps = [g.model_dump() for g in parsed.gaps]
            follow_ups = list(parsed.follow_up_queries)
        else:
            gaps = []
            follow_ups = []
            unsupported_or_sparse = [
                c for c in claims if c.get("verification_status") in {"insufficient_evidence", "unverified"}
            ]
            contradicted = [c for c in claims if c.get("verification_status") == "contradicted"]
            if len(papers) < 2 or unsupported_or_sparse:
                gaps.append(
                    {
                        "gap_type": "retrieval_gap",
                        "title": "Limited Literature Coverage",
                        "description": (
                            f"Only {len(papers)} papers and {len(claims)} claims analyzed; "
                            f"{len(unsupported_or_sparse)} claims lack sufficient empirical backing."
                        ),
                        "is_retrieval_gap": True,
                        "suggested_direction": f"Expand literature search for empirical evaluations on {question[:60]}",
                    }
                )
                follow_ups.append(f"{question} empirical benchmark dataset")
            if contradicted:
                gaps.append(
                    {
                        "gap_type": "contradiction",
                        "title": "Conflicting Empirical Findings",
                        "description": f"{len(contradicted)} claims show contradicting passage evidence.",
                        "is_retrieval_gap": False,
                        "suggested_direction": "Compare experimental setups and datasets across conflicting studies.",
                    }
                )
            if not gaps:
                gaps.append(
                    {
                        "gap_type": "unaddressed",
                        "title": "Longitudinal & Cross-Domain Generalization",
                        "description": "Most evaluated studies focus on narrow benchmarks without long-horizon validation.",
                        "is_retrieval_gap": False,
                        "suggested_direction": "Conduct standardized multi-domain longitudinal replication.",
                    }
                )

        return (
            {"research_gaps": gaps, "follow_up_queries": follow_ups},
            f"Identified {len(gaps)} research gaps and {len(follow_ups)} follow-up queries",
            "gap_analysis",
            p_ver,
            t_in,
            t_out,
        )

    return await _run_node(state, "gap_analyst", _run)


# ──────────────────────────────────────────────────────────────────────────────
# 9. Reviewer & Synthesizer Agent
# ──────────────────────────────────────────────────────────────────────────────


def _audit_citations(
    papers: list[dict[str, Any]],
    passages: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float]:
    """Verify that every report citation maps to a real paper and real passage."""
    papers_by_id = {str(p.get("id")): p for p in papers if p.get("id")}
    passages_by_id = {str(p.get("id")): p for p in passages if p.get("id")}

    cited_by_paper: dict[str, str | None] = {}
    for ev in evidence:
        pid_str = str(ev.get("passage_id") or "")
        passage = passages_by_id.get(pid_str)
        if not passage:
            continue
        paper_id = str(passage.get("paper_id") or "")
        if paper_id in papers_by_id and paper_id not in cited_by_paper:
            cited_by_paper[paper_id] = pid_str

    # Also ensure included papers with passages are indexed deterministically
    for p in papers:
        pid = str(p.get("id") or "")
        if pid and pid not in cited_by_paper:
            matching_passage = next(
                (str(ps["id"]) for ps in passages if str(ps.get("paper_id")) == pid),
                None,
            )
            cited_by_paper[pid] = matching_passage

    citations: list[dict[str, Any]] = []
    verified_count = 0
    for idx, (paper_id, passage_id) in enumerate(cited_by_paper.items(), start=1):
        paper = papers_by_id.get(paper_id)
        if not paper:
            continue
        is_verified = bool(paper.get("title")) and (passage_id is None or passage_id in passages_by_id)
        if is_verified:
            verified_count += 1
        citations.append(
            {
                "citation_index": idx,
                "inline_tag": f"[{idx}]",
                "paper_id": paper_id,
                "passage_id": passage_id,
                "title": paper.get("title", "Untitled"),
                "published_year": paper.get("published_year"),
                "doi": paper.get("doi"),
                "url": paper.get("url") or paper.get("pdf_url"),
                "verified": is_verified,
            }
        )

    audit_score = round(verified_count / max(1, len(citations)), 4) if citations else 0.0
    return citations, audit_score


def _render_academic_report(
    *,
    report_title: str,
    question: str,
    papers: list[dict[str, Any]],
    passages: list[dict[str, Any]],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
    hypotheses: list[str],
    methodologies: list[str],
    limitations: list[str],
    citations: list[dict[str, Any]],
    sub_queries: list[str],
) -> str:
    """Render deterministic 14-section evidence-grounded academic Markdown report."""
    supported = [c for c in claims if c.get("verification_status") == "supported"]
    contradicted = [c for c in claims if c.get("verification_status") == "contradicted"]
    insufficient = [
        c for c in claims if c.get("verification_status") in {"insufficient_evidence", "unverified"}
    ]

    lines = [
        f"# {report_title}",
        "",
        "## 1. Executive Summary",
        f"This systematic synthesis evaluates **{question}** across {len(papers)} academic papers and {len(passages)} extracted passages.",
        f"Of {len(claims)} atomic scientific claims, {len(supported)} are supported, {len(contradicted)} are contradicted, and {len(insufficient)} have insufficient evidence.",
        "",
        "## 2. Research Background",
        f"Investigation into '{question}' requires reconciling theoretical formulations with empirical evaluation across diverse benchmarks.",
        "",
        "## 3. Research Questions",
    ]
    for sq in sub_queries:
        lines.append(f"- {sq}")

    lines += [
        "",
        "## 4. Research Methodology",
        "Literature was retrieved using hybrid RAG (BM25 + dense embeddings + Reciprocal Rank Fusion) and verified via multi-agent peer review.",
    ]
    for m in methodologies:
        lines.append(f"- {m}")

    lines += ["", "## 5. Literature Review"]
    for cit in citations:
        yr = cit.get("published_year") or "n.d."
        url = cit.get("url") or "#"
        lines.append(f"- {cit['inline_tag']} **[{cit['title']}]({url})** ({yr})")

    lines += [
        "",
        "## 6. Comparative Analysis",
        "| Claim | Type | Status | Confidence |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for c in claims:
        lines.append(
            f"| {c['claim_text']} | `{c.get('claim_type', 'finding')}` | `{c.get('verification_status', 'unverified')}` | {int(float(c.get('confidence', 0.5)) * 100)}% |"
        )

    lines += ["", "## 7. Key Findings"]
    for idx, c in enumerate(claims, 1):
        label = "Empirical Finding" if c.get("is_empirical", True) else "Interpretation / Hypothesis"
        lines.append(f"### {idx}. {label} ({c.get('verification_status', 'unverified')})")
        lines.append(f"> {c['claim_text']}")
        lines.append("")

    lines += ["## 8. Supporting Evidence"]
    supp_evs = [e for e in evidence if e.get("support_type") == "supporting"]
    if supp_evs:
        for ev in supp_evs:
            lines.append(f"- **[SUPPORTING]** {ev['explanation']}")
    else:
        lines.append("- No strictly supporting passage links were confirmed; see contextual evidence.")

    lines += ["", "## 9. Contradicting Evidence"]
    contra_evs = [e for e in evidence if e.get("support_type") == "contradicting"]
    if contra_evs:
        for ev in contra_evs:
            lines.append(f"- **[CONTRADICTING]** {ev['explanation']}")
    else:
        lines.append("- No direct empirical contradictions detected in the retrieved passage set.")

    lines += ["", "## 10. Research Gaps"]
    for g in gaps:
        tag = "Retrieval Coverage Gap" if g.get("is_retrieval_gap") else g.get("gap_type", "Gap").title()
        lines.append(f"- **[{tag}] {g['title']}**: {g['description']}")

    lines += ["", "## 11. Future Research Directions"]
    for g in gaps:
        if g.get("suggested_direction"):
            lines.append(f"- {g['suggested_direction']}")
    for h in hypotheses:
        lines.append(f"- *Testable Hypothesis*: {h}")

    lines += ["", "## 12. Limitations"]
    if limitations:
        for lim in limitations:
            lines.append(f"- {lim}")
    else:
        lines.append("- Analysis is bounded by retrieved open-access abstracts and PDFs.")

    lines += [
        "",
        "## 13. Conclusion",
        f"Evidence synthesis across {len(papers)} sources provides grounded support for {len(supported)} of {len(claims)} claims while flagging {len(gaps)} unresolved gaps.",
        "",
        "## 14. References",
    ]
    for cit in citations:
        yr = cit.get("published_year") or "n.d."
        doi_str = f" DOI: {cit['doi']}" if cit.get("doi") else ""
        lines.append(f"{cit['citation_index']}. {cit['title']} ({yr}).{doi_str}")

    lines += ["", "---", "*Report generated by ResearchOS (LangGraph 9-Agent Pipeline + Google Gemini).*"]
    return "\n".join(lines)


async def reviewer_synthesizer_node(state: dict[str, Any]) -> dict[str, Any]:
    """Review quality/coverage, decide on bounded re-research, audit citations, and synthesize report."""

    async def _run():
        question = state["question"]
        papers = list(state.get("papers") or [])
        passages = list(state.get("passages") or [])
        claims = list(state.get("claims") or [])
        evidence = list(state.get("claim_evidence") or [])
        gaps = list(state.get("research_gaps") or [])
        follow_ups = list(state.get("follow_up_queries") or [])
        iteration = int(state.get("iteration", 0))
        max_iterations = int(state.get("max_iterations", 2))
        director_plan = state.get("director_plan") or {}
        run_id = state.get("run_id")
        strict = bool(state.get("strict_llm", False))

        supported_count = sum(
            1 for c in claims if c.get("verification_status") in {"supported", "partially_supported"}
        )
        min_papers = int(director_plan.get("min_papers_required", 1))
        min_claims = int(director_plan.get("min_claims_required", 1))

        # Check if an additional bounded discovery iteration is warranted
        has_retrieval_gap = any(g.get("is_retrieval_gap") for g in gaps)
        can_iterate = (
            iteration + 1 < max_iterations
            and bool(follow_ups)
            and bool(state.get("enable_iterative_discovery", False))
            and (len(papers) < min_papers or supported_count < min_claims or has_retrieval_gap)
        )

        if can_iterate:
            review = ReviewerAssessment(
                quality_passed=False,
                evidence_coverage_score=round(supported_count / max(1, len(claims)), 2),
                needs_additional_research=True,
                review_notes=[
                    f"Iteration {iteration + 1}: triggering additional discovery for {len(follow_ups)} follow-up queries."
                ],
            )
            return (
                {
                    "review_result": review.model_dump(),
                    "iteration": iteration + 1,
                },
                f"Requested additional research iteration ({iteration + 1}/{max_iterations})",
                "reviewer_quality_gate",
                "v1.0.0",
                0,
                0,
            )

        # Final synthesis & citation audit
        citations, audit_score = _audit_citations(papers, passages, evidence)
        report_title = f"ResearchOS Synthesis Report: {question.strip()}"

        papers_block = "\n".join(
            f"[{c['citation_index']}] {c['title']} ({c.get('published_year', 'n.d.')})"
            for c in citations
        ) or "No papers."
        claims_block = "\n".join(
            f"- [{c.get('verification_status', 'unverified')}] {c['claim_text']}"
            for c in claims
        ) or "No claims."
        gaps_block = "\n".join(f"- {g['title']}: {g['description']}" for g in gaps) or "None."
        methods_block = "\n".join(f"- {m}" for m in (state.get("methodologies") or [])) or "Standard extraction."

        tpl = prompt_registry.get("report_synthesis")
        markdown_content = ""
        t_in = 0
        t_out = 0
        if gemini_client.is_configured:
            try:
                rendered = tpl.render(
                    question=question,
                    paper_count=len(papers),
                    papers_block=papers_block,
                    methods_block=methods_block,
                    claims_block=claims_block,
                    gaps_block=gaps_block,
                )
                gen_res = await gemini_client.generate_text(
                    rendered,
                    system_instruction=tpl.system_instruction,
                    run_id=run_id,
                    agent_name="reviewer_synthesizer",
                    prompt_name=tpl.name,
                    prompt_version=tpl.version,
                )
                t_in = gen_res.usage.input_tokens
                t_out = gen_res.usage.output_tokens
                if len(gen_res.text) > 300:
                    markdown_content = gen_res.text
            except GeminiError as exc:
                logger.warning("Synthesizer Gemini generation failed: %s", exc)
                if strict:
                    raise

        if not markdown_content:
            markdown_content = _render_academic_report(
                report_title=report_title,
                question=question,
                papers=papers,
                passages=passages,
                claims=claims,
                evidence=evidence,
                gaps=gaps,
                hypotheses=list(state.get("hypotheses") or []),
                methodologies=list(state.get("methodologies") or []),
                limitations=list(state.get("limitations") or []),
                citations=citations,
                sub_queries=list(state.get("sub_queries") or []),
            )

        coverage_score = round(supported_count / max(1, len(claims)), 4) if claims else 0.0
        review = ReviewerAssessment(
            quality_passed=True,
            evidence_coverage_score=coverage_score,
            needs_additional_research=False,
            review_notes=[f"Citation audit score: {audit_score}"],
        )

        structured_content = {
            "title": report_title,
            "executive_summary": f"Autonomous synthesis across {len(papers)} papers addressing '{question}'.",
            "total_papers_analyzed": len(papers),
            "total_passages_extracted": len(passages),
            "claims_count": len(claims),
            "supported_claims_count": supported_count,
            "gaps_count": len(gaps),
            "citation_audit_score": audit_score,
            "citations": citations,
            "claims": claims,
            "evidence": evidence,
            "gaps": gaps,
            "hypotheses": list(state.get("hypotheses") or []),
        }

        return (
            {
                "review_result": review.model_dump(),
                "report_title": report_title,
                "markdown_content": markdown_content,
                "structured_content": structured_content,
                "citations": citations,
                "status": "completed",
            },
            f"Synthesized final report ({len(markdown_content)} chars, citation audit={audit_score})",
            tpl.name,
            tpl.version,
            t_in,
            t_out,
        )

    return await _run_node(state, "reviewer_synthesizer", _run)
