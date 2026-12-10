# ResearchOS — Autonomous Multi-Agent Scientific Research & Evidence Intelligence Platform

ResearchOS is an autonomous, evidence-grounded multi-agent scientific research platform built on **FastAPI**, **LangGraph**, **Google Gemini (`google-genai`)**, **PostgreSQL + pgvector**, **Google OAuth 2.0 PKCE / OIDC**, and **React + TypeScript + Vite**.

---

## Architecture

- **Frontend (`frontend/`)**: React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, Radix UI.
- **Canonical Backend & AI Engine (`ai-service/`)**:
  - **Authentication**: Google OAuth 2.0 Authorization Code Flow + PKCE + OpenID Connect with server-side opaque `HttpOnly` sessions (`app/api/auth.py`, `app/services/auth_service.py`).
  - **Centralized Gemini Client**: Single `google-genai` integration with structured Pydantic outputs, bounded retries, rate-limit/timeout normalization, prompt registry with `<untrusted_evidence>` injection boundaries, and token/cost budgets (`app/llm/gemini_client.py`, `app/llm/prompts.py`).
  - **Literature & Hybrid RAG**: Concurrent discovery across arXiv, Semantic Scholar, and OpenAlex (`app/providers/`), SSRF-hardened PDF downloads & PyMuPDF extraction (`app/services/pdf_extractor.py`), deduplicated ingestion (`app/services/ingestion.py`), and Hybrid RAG combining `BM25Okapi` + `pgvector` cosine similarity + Reciprocal Rank Fusion + deterministic reranking (`app/services/retrieval.py`).
  - **9-Agent LangGraph Workflow**: Research Director, Research Planner, Literature Discovery, Document Intelligence, Evidence Retrieval, Scientific Reasoning, Evidence Verification, Research Gap Analyst, and Reviewer & Synthesizer (`app/agents/specialists.py`, `app/agents/research_graph.py`, `app/agents/run_manager.py`).
  - **Provenance & Reports**: 7-point citation audit (`app/services/citation_audit.py`), report versioning (`app/repositories/research_repository.py`), and UTF-8 Markdown + A4 PyMuPDF PDF export (`app/services/report_export.py`).
  - **Evaluations**: Reproducible E1–E5 benchmark suite (`app/evaluation/`).

---

## Quick Start (Local Development)

### 1. Configure Environment Variables

Copy `.env.example` to `ai-service/.env` (or root `.env`) and fill in your credentials:
- `DATABASE_URL`: PostgreSQL 16 + `pgvector` connection string
- `GEMINI_API_KEY`: Google Gemini API key (only supported LLM provider)
- `GOOGLE_CLIENT_ID` & `GOOGLE_CLIENT_SECRET`: Google OAuth 2.0 credentials (see [GOOGLE_OAUTH_SETUP.md](docs/GOOGLE_OAUTH_SETUP.md))
- `SESSION_SECRET`: Random 32+ byte secret

### 2. Run Database Migrations & Maintenance

```powershell
cd ai-service
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.database.maintenance
```

### 3. Start Backend & Frontend

**Terminal 1 (FastAPI Backend — port 8000):**
```powershell
cd ai-service
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload
```

**Terminal 2 (React Frontend — port 5173):**
```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser (or `http://localhost:8000/docs` for OpenAPI Swagger docs).

---

## Docker Compose Deployment

```powershell
cp .env.example .env
# Edit .env with your GEMINI_API_KEY and Google OAuth credentials
docker compose up --build
```

Services:
- **PostgreSQL + pgvector**: `localhost:5432`
- **FastAPI Backend** (auto-runs `alembic upgrade head` and `maintenance` on startup): `localhost:8000`
- **Frontend (Nginx)**: `localhost:5173`

---

## Running Tests & Quality Checks

### Backend (Pytest & Ruff)
```powershell
.\ai-service\.venv\Scripts\python.exe -m pytest ai-service/tests -v
.\ai-service\.venv\Scripts\python.exe -m ruff check ai-service/app ai-service/tests
```

### Frontend (TypeScript, Oxlint, Vitest, Production Build)
```powershell
npm run typecheck --prefix frontend
npm run lint --prefix frontend
npm test --prefix frontend
npm run build --prefix frontend
```
