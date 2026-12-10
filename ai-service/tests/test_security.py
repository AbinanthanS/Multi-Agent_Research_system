"""Security test suite for ResearchOS (OIDC, Sessions, CSRF, Isolation, Headers)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.errors import ForbiddenError
from app.database.session import get_db_session
from app.main import app
from app.models.entities import Report, ResearchRun, User
from app.repositories.research_repository import ResearchRepository
from app.services.auth_service import get_user_from_session_token


@pytest.mark.asyncio
async def test_google_login_requires_configured_credentials(monkeypatch):
    """Do not redirect to Google with fake credentials when OAuth is unconfigured."""
    monkeypatch.setattr(
        "app.api.auth.get_settings",
        lambda: Settings(_env_file=None, GOOGLE_CLIENT_ID=None, GOOGLE_CLIENT_SECRET=None),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/v1/auth/google/login")
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "GOOGLE_OAUTH_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_google_login_blocks_unsafe_redirect_uri(monkeypatch):
    """Reject untrusted redirect_uri targets."""
    monkeypatch.setattr(
        "app.api.auth.get_settings",
        lambda: Settings(
            _env_file=None,
            GOOGLE_CLIENT_ID="real-client-id",
            GOOGLE_CLIENT_SECRET="real-secret",
            BACKEND_URL="http://localhost:8000",
        ),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/auth/google/login?redirect_uri=https://evil.attacker.example/steal"
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "UNSAFE_REDIRECT"


@pytest.mark.asyncio
async def test_oauth_callback_rejects_invalid_state_and_missing_verifier():
    """Verify OAuth CSRF state check and PKCE verifier check."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Mismatched state cookie vs query param
        resp1 = await client.get(
            "/api/v1/auth/google/callback?code=abc&state=attacker-state",
            cookies={"oauth_state": "legit-state", "oauth_verifier": "verif"},
        )
        assert resp1.status_code == 401
        assert resp1.json()["error"]["code"] == "CSRF_MISMATCH"

        # Missing PKCE verifier cookie
        resp2 = await client.get(
            "/api/v1/auth/google/callback?code=abc&state=legit-state",
            cookies={"oauth_state": "legit-state"},
        )
        assert resp2.status_code == 401
        assert resp2.json()["error"]["code"] == "VERIFIER_MISSING"


@pytest.mark.asyncio
async def test_expired_session_rejected_and_protected_routes_require_auth():
    """Verify unauthenticated & expired sessions receive 401 on protected routes."""
    mock_db = AsyncMock()
    mock_db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: None)
    user = await get_user_from_session_token(mock_db, "expired-or-unknown-token")
    assert user is None

    async def _fake_db():
        yield mock_db

    app.dependency_overrides[get_db_session] = _fake_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            for path in ("/api/v1/auth/me", "/api/v1/projects", "/api/v1/runs"):
                r = await client.get(path)
                assert r.status_code == 401
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_csrf_untrusted_origin_blocked_and_security_headers_present():
    """Verify state-changing requests with untrusted Origin are blocked with 403."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/evidence/audit",
            json={"papers": [], "passages": [], "claims": [], "evidence": [], "citations": []},
            headers={"Origin": "https://evil-site.example"},
        )
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "CSRF_ORIGIN_FORBIDDEN"

        health_resp = await client.get("/health")
        assert health_resp.headers["x-content-type-options"] == "nosniff"
        assert health_resp.headers["x-frame-options"] == "DENY"


@pytest.mark.asyncio
async def test_cross_user_isolation_on_runs_and_reports():
    """Ensure User B cannot read User A's research run or report."""
    user_a_id = uuid.uuid4()
    user_b = User(id=uuid.uuid4(), email="b@example.org", is_active=True, is_superuser=False)
    run_a = ResearchRun(
        id=uuid.uuid4(),
        owner_id=user_a_id,
        question="Confidential research",
        status="completed",
        filters={},
    )
    report_a = Report(
        id=uuid.uuid4(),
        run_id=run_a.id,
        version=1,
        title="Confidential report",
        markdown_content="# Secret",
        run=run_a,
    )

    mock_db = AsyncMock()
    mock_db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: report_a)
    with pytest.raises(ForbiddenError):
        await ResearchRepository.get_report_by_id(mock_db, report_a.id, user_b)
