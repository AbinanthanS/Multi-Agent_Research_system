# Legacy Audit Report — Multi-Agent Research System to ResearchOS

**Date:** 2026-11-30  
**Status:** Completed Baseline Audit  
**Auditor:** Principal Software Architect & Lead AI Engineer  

---

## 1. Executive Summary

An exhaustive audit of the existing codebase (`frontend/`, `backend/`, `ai-service/`, database migrations, and environment configuration) was executed. Both unit and integration test suites were evaluated across all layers.

The audit establishes:
1. **AI Service (`ai-service/`)**:
   - Built on FastAPI, PyMuPDF, `google-genai` SDK (`google.genai`), LangGraph, and pgvector.
   - 19 out of 19 automated tests pass cleanly (`test_config.py`, `test_errors.py`, `test_health.py`, `test_pdf_extractor.py`, `test_ready.py`, `test_research_pipeline.py`).
   - Already has working PDF extraction, safe stream download with size limits, structure-aware sentence chunking, vector embeddings, and LangGraph workflow structure.
   - Requires expansion to the target 9-agent scientific research architecture, full hybrid RAG with reciprocal rank fusion (RRF), claim provenance linking, and centralized Gemini client management.

2. **Backend (`backend/`)**:
   - Built with Node.js/Express, raw `pg` queries, and paper discovery integrations (`arXiv`, `Semantic Scholar`, `OpenAlex`).
   - 9 out of 9 tests pass cleanly against PostgreSQL and provider HTTP mocks.
   - Maintains overlapping route handling and business logic with `ai-service`.
   - **Architectural Consolidation Decision**: In accordance with Section 4 of the Master Instructions, consolidating backend logic and paper discovery into the authoritative FastAPI service (`backend/app` / `ai-service`) provides a unified type-safe Python backend with direct access to SQLAlchemy 2.x, Alembic, LangGraph, pgvector, and Google Gemini SDK. Academic provider clients (`arxiv`, `semantic_scholar`, `openalex`) with full rate-limiting and normalization are migrated into Python.

3. **Frontend (`frontend/`)**:
   - Modern React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, Radix UI.
   - Typechecks with 0 errors (`tsc --noEmit`).
   - Clean UI components for research workspace, literature discovery, evidence cards, and markdown report rendering.
   - Missing production Google OAuth 2.0 PKCE / OIDC integration, agent monitor for all 9 agents, interactive evaluation dashboard, and direct connection to unified API endpoints.

---

## 2. Test Suite Baseline Results

| Layer | Runner / Tool | Total Tests | Passed | Failed | Notes |
|---|---|---|---|---|---|
| `ai-service` | pytest | 19 | 19 | 0 | Config, error handlers, health, PDF extraction, ready check, LangGraph pipeline pass |
| `backend` | node --test | 9 | 9 | 0 | Paper discovery normalization, run persistence, and mock orchestration pass |
| `frontend` | tsc --noEmit / oxlint | Typecheck / Lint | Clean | 0 err (6 warn) | Compiles cleanly; minor fast-refresh warnings in utility exports |

---

## 3. Key Findings & Deficiencies to Address

1. **Dual Backend Redundancy**:
   - Two backends (Node.js on 4000 and FastAPI on 8000) introduce network hops, serialized JSON duplication, and split schema definitions.
   - Target solution: Unify into canonical FastAPI backend, preserving the tested paper search logic and database constraints.

2. **Authentication**:
   - No OIDC Google login exists; workspace authorization currently relies on static workspace headers (`x-workspace-id`).
   - Target solution: Implement Google OAuth 2.0 PKCE + OpenID Connect with secure HTTP-only cookies, session rotation, CSRF protection, and user ownership isolation.

3. **Multi-Agent Research Engine**:
   - Current graph has 4 stages (Planner, Extractor, Critic, Synthesizer).
   - Target architecture mandates 9 specialized agents:
     1. Research Director
     2. Research Planner
     3. Literature Discovery Agent
     4. Document Intelligence Agent
     5. Evidence Retrieval Agent (Dense + Sparse Hybrid RAG + RRF)
     6. Scientific Reasoning Agent
     7. Evidence Verification Agent (5-state verification)
     8. Research Gap Analyst
     9. Reviewer & Synthesizer
   - Must be orchestrated using LangGraph with state checkpoints, bounded iterations, and recovery.

4. **Gemini Client**:
   - Centralize client using official `google-genai` SDK with usage tracking, token accounting, retries, and schema validation.
   - Restrict AI provider strictly to Google Gemini.
