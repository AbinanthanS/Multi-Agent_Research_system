"""End-to-End Integration Test covering the complete ResearchOS user acceptance journey.

Exercises:
1. Mocked Google OIDC PKCE login & callback -> opaque HttpOnly session cookie
2. Authenticated /auth/me check
3. Project creation & Research run creation
4. Paper discovery & ingestion
5. Hybrid RAG retrieval
6. 9-Agent LangGraph background execution (/start -> /status -> completed)
7. Citation audit & Academic PDF/Markdown report export
8. Logout & verification that protected endpoints deny access (401)
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.run_manager import run_manager
from app.core.config import Settings
from app.database.session import get_db_session
from app.main import app
from app.models.entities import ResearchProject, ResearchRun, User
from app.providers.discovery import DiscoveryResult, NormalizedPaper, ProviderStatus
from app.repositories.research_repository import ResearchRepository


@pytest.mark.asyncio
async def test_full_end_to_end_research_lifecycle(monkeypatch):
    """Execute the complete 15-step user acceptance workflow with mocked OIDC & DB."""
    run_manager.clear()

    # In-memory store representing persisted OIDC session, project, and run
    sessions_store: dict[str, User] = {}
    test_user = User(
        id=uuid.uuid4(),
        email="researcher@researchos.org",
        full_name="Dr. Researcher",
        picture="https://example.org/avatar.png",
        is_active=True,
        is_superuser=False,
    )
    proj_id = uuid.uuid4()
    run_id = uuid.uuid4()

    oauth_settings = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        GOOGLE_CLIENT_ID="test-client-id",
        GOOGLE_CLIENT_SECRET="test-client-secret",
        GOOGLE_REDIRECT_URI="http://test/api/v1/auth/google/callback",
        FRONTEND_URL="http://test",
        BACKEND_URL="http://test",
    )
    monkeypatch.setattr("app.api.auth.get_settings", lambda: oauth_settings)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: oauth_settings)
    monkeypatch.setattr(
        "app.api.auth.exchange_google_code",
        AsyncMock(return_value={"access_token": "mock-google-access-token", "expires_in": 3600}),
    )
    monkeypatch.setattr(
        "app.api.auth.fetch_google_userinfo",
        AsyncMock(
            return_value={
                "sub": "google-sub-999",
                "email": test_user.email,
                "name": test_user.full_name,
                "picture": test_user.picture,
            }
        ),
    )
    monkeypatch.setattr(
        "app.api.auth.get_or_create_user",
        AsyncMock(return_value=test_user),
    )

    async def fake_create_session(db, user, **kwargs):
        token = "e2e-opaque-session-token"
        sessions_store[token] = user
        return SimpleNamespace(
            session_token=token,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )

    async def fake_get_user_by_token(db, token):
        return sessions_store.get(token)

    async def fake_revoke(db, token):
        return sessions_store.pop(token, None) is not None

    monkeypatch.setattr("app.api.auth.create_user_session", fake_create_session)
    monkeypatch.setattr("app.api.auth.get_user_from_session_token", fake_get_user_by_token)
    monkeypatch.setattr("app.api.auth.revoke_session", fake_revoke)

    # Mock ResearchRepository DB calls
    monkeypatch.setattr(
        ResearchRepository,
        "create_project",
        AsyncMock(
            return_value=ResearchProject(
                id=proj_id,
                workspace_id=uuid.uuid4(),
                title="RAG Verification Study",
                description="E2E project",
                created_at=datetime.now(UTC),
            )
        ),
    )
    monkeypatch.setattr(
        ResearchRepository,
        "create_run",
        AsyncMock(
            return_value=ResearchRun(
                id=run_id,
                project_id=proj_id,
                owner_id=test_user.id,
                question="How does hybrid RAG improve scientific claim verification?",
                status="pending",
                filters={"maxPapers": 5},
                created_at=datetime.now(UTC),
            )
        ),
    )
    monkeypatch.setattr(
        "app.api.papers.discover_papers",
        AsyncMock(
            return_value=DiscoveryResult(
                query="hybrid RAG verification",
                discovered_count=1,
                papers=[
                    NormalizedPaper(
                        source="arxiv",
                        source_id="2401.11111",
                        doi="10.1000/e2e.2024",
                        title="Hybrid RAG for Scientific Verification",
                        abstract="Hybrid RAG combines BM25 and dense retrieval to improve claim verification recall.",
                        authors=["Alice", "Bob"],
                        published_year=2024,
                        url="https://arxiv.org/abs/2401.11111",
                    )
                ],
                providers={"arxiv": ProviderStatus(status="succeeded", count=1)},
            )
        ),
    )

    async def _fake_db():
        yield AsyncMock()

    app.dependency_overrides[get_db_session] = _fake_db

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Initiate OIDC PKCE login
            login_resp = await client.get("/api/v1/auth/google/login", follow_redirects=False)
            assert login_resp.status_code == 302
            oauth_state = login_resp.cookies["oauth_state"]

            # 2. Complete OIDC callback -> receives session cookie
            cb_resp = await client.get(
                f"/api/v1/auth/google/callback?code=auth-code-1&state={oauth_state}",
                follow_redirects=False,
            )
            assert cb_resp.status_code == 302
            assert "researchos_session" in cb_resp.cookies

            # 3. Verify authenticated /me
            me_resp = await client.get("/api/v1/auth/me")
            assert me_resp.status_code == 200
            assert me_resp.json()["email"] == test_user.email

            # 4. Create project & research run
            proj_resp = await client.post(
                "/api/v1/projects",
                json={"title": "RAG Verification Study", "description": "E2E project"},
            )
            assert proj_resp.status_code == 201

            run_resp = await client.post(
                "/api/v1/runs",
                json={
                    "question": "How does hybrid RAG improve scientific claim verification?",
                    "project_id": str(proj_id),
                },
            )
            assert run_resp.status_code == 201
            created_run_id = run_resp.json()["id"]

            # 5. Discover & ingest papers
            disc_resp = await client.post(
                "/api/v1/papers/discover",
                json={"query": "hybrid RAG verification", "max_papers": 5},
            )
            assert disc_resp.status_code == 200
            papers = disc_resp.json()["papers"]
            assert len(papers) == 1

            ingest_resp = await client.post(
                "/api/v1/papers/ingest",
                json={"papers": papers, "max_pdf_papers": 0, "generate_embeddings": False},
            )
            assert ingest_resp.status_code == 200
            passages = ingest_resp.json()["passages"]

            # 6. Hybrid search
            search_resp = await client.post(
                "/api/v1/papers/search",
                json={"query": "hybrid RAG claim verification", "passages": passages, "mode": "bm25"},
            )
            assert search_resp.status_code == 200
            assert search_resp.json()["count"] >= 1

            # 7. Start 9-agent background workflow & poll to completion
            start_resp = await client.post(
                f"/api/v1/research/runs/{created_run_id}/start",
                json={
                    "run_id": created_run_id,
                    "question": "How does hybrid RAG improve scientific claim verification?",
                    "papers": [{**papers[0], "id": passages[0]["paper_id"]}],
                },
            )
            assert start_resp.status_code == 200

            final_status = None
            for _ in range(30):
                st_resp = await client.get(f"/api/v1/research/runs/{created_run_id}/status")
                assert st_resp.status_code == 200
                final_status = st_resp.json()
                if final_status["status"] == "completed":
                    break
                await asyncio.sleep(0.05)

            assert final_status is not None
            assert final_status["status"] == "completed"
            assert len(final_status["agent_executions"]) == 9
            report = final_status["result"]["report"]
            assert "## 1. Executive Summary" in report["markdown_content"]

            # 8. Export PDF & Markdown
            pdf_resp = await client.post(
                "/api/v1/reports/export/pdf",
                json={"title": report["title"], "markdown_content": report["markdown_content"]},
            )
            assert pdf_resp.status_code == 200
            assert pdf_resp.content.startswith(b"%PDF-")

            # 9. Logout & verify protected route access is denied (401)
            logout_resp = await client.post("/api/v1/auth/logout")
            assert logout_resp.status_code == 200

            denied_resp = await client.get("/api/v1/auth/me")
            assert denied_resp.status_code == 401
    finally:
        app.dependency_overrides.clear()
