# ResearchOS Target Architecture Specification

**Status:** Canonical Target Architecture  
**Author:** Principal Software Architect & Application Security Engineer  

---

## 1. High-Level Architecture Overview

ResearchOS operates as a unified, high-performance platform:

```
[ Frontend: React 19 + TypeScript + Vite + Tailwind CSS ]
                       │
             HTTPS / REST API / SSE
                       ▼
[ Canonical FastAPI Backend & Research Engine ]
   ├── API & Core Layer (Routers, Pydantic v2 schemas, OIDC Auth, Session Guards)
   ├── Multi-Agent Orchestration (LangGraph stateful workflow with 9 specialized agents)
   ├── Centralized Google Gemini GenAI Client (google.genai SDK)
   ├── Ingestion & Academic Providers (arXiv, Semantic Scholar, OpenAlex, PyMuPDF)
   ├── Hybrid RAG Engine (pgvector dense search + BM25 sparse search + RRF ranking)
   └── Persistence Layer (SQLAlchemy 2.x async ORM + Alembic migrations)
                       │
                       ▼
[ PostgreSQL 16 + pgvector ]
   ├── Authentication & Workspaces (users, oauth_accounts, sessions, workspaces)
   ├── Research Projects & Runs (projects, runs, execution state)
   ├── Academic Literature (papers, documents, passages, embeddings)
   ├── Scientific Knowledge (hypotheses, claims, evidence_links, gaps)
   └── Reports & Evaluations (reports, citations, benchmarks)
```

---

## 2. Nine Specialized Agents & Responsibilities

| # | Agent Name | Primary Responsibility | Input / Output Schema |
|---|---|---|---|
| 1 | **Research Director** | Evaluates research scope, sets iteration budgets, oversees quality gates | `ResearchDirectorInput` -> `DirectorPlan` |
| 2 | **Research Planner** | Decomposes scientific question into dimensional sub-queries | `PlannerInput` -> `SubQuestionPlan` |
| 3 | **Literature Discovery** | Queries arXiv, Semantic Scholar, OpenAlex with deduplication & ranking | `DiscoveryQuery` -> `List[PaperRecord]` |
| 4 | **Document Intelligence**| Safe PDF acquisition, section parsing, methodology & dataset extraction | `PDFContent` -> `List[DocumentPassage]` |
| 5 | **Evidence Retrieval** | Dense pgvector + Sparse BM25 + Reciprocal Rank Fusion (RRF) | `RetrievalQuery` -> `List[RankedEvidence]` |
| 6 | **Scientific Reasoning**| Extracts atomic empirical claims, synthesizes hypotheses across papers | `EvidenceContext` -> `List[AtomicClaim]` |
| 7 | **Evidence Verification**| Validates claims against source passages (`supported`, `contradicted`, etc.) | `ClaimVerificationInput` -> `ClaimStatus` |
| 8 | **Research Gap Analyst** | Uncovers underexplored areas, methodology weaknesses, contradictions | `KnowledgeContext` -> `List[ResearchGap]` |
| 9 | **Reviewer & Synthesizer**| Evaluates coverage, audits citations, produces publication-grade report | `SynthesisInput` -> `ResearchReport` |

---

## 3. Security & Authentication Architecture

- **Google OAuth 2.0 + OpenID Connect (OIDC)**: Authorization Code Flow with PKCE.
- **Session Strategy**: Cryptographically signed opaque session tokens stored in `HttpOnly`, `SameSite=Lax`, `Secure` cookies.
- **CSRF Protection**: Double-submit cookie or Anti-CSRF token verification on state-modifying endpoints (`POST`, `PUT`, `DELETE`).
- **Resource Isolation**: Every research project, run, and paper belongs to a validated `workspace_id` and `user_id`. Direct authorization checks enforce strict multi-tenant boundaries.
- **Prompt Injection Defense**: Academic texts, abstracts, and PDF passages are treated as untrusted strings wrapped in boundary delimiters. Agent system prompts strictly isolate data from instruction parsing.
