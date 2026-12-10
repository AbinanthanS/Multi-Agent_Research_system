"""Authentication API Router for Google OAuth 2.0 PKCE / OIDC.

Endpoints:
- GET  /api/v1/auth/providers          — List enabled identity providers
- GET  /api/v1/auth/google/login       — Initiate PKCE login flow (sets state & verifier cookies)
- GET  /api/v1/auth/google/callback    — Exchange authorization code for session
- GET  /api/v1/auth/me                 — Get current authenticated user profile
- POST /api/v1/auth/logout             — Invalidate active session and clear cookie
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    Request,
    Response,
    status,
)
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import (
    AuthenticationError,
    BadRequestError,
    ServiceUnavailableError,
)
from app.database.session import get_db_session
from app.models.entities import User
from app.services.auth_service import (
    UserProfile,
    build_google_auth_url,
    create_user_session,
    exchange_google_code,
    fetch_google_userinfo,
    generate_code_challenge,
    generate_code_verifier,
    generate_secure_token,
    get_or_create_user,
    get_user_from_session_token,
    revoke_session,
)

logger = logging.getLogger("research_os.api.auth")
router = APIRouter(prefix="/auth", tags=["Authentication"])


# ──────────────────────────────────────────────────────────────────────────────
# Dependency: Current Authenticated User
# ──────────────────────────────────────────────────────────────────────────────

async def get_current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    """FastAPI dependency to authenticate requests using secure session cookie or Bearer token."""
    settings = get_settings()
    session_token = request.cookies.get(settings.SESSION_COOKIE_NAME)

    # Also support Authorization: Bearer <session_token> for programmatic / API access
    auth_header = request.headers.get("Authorization")
    if not session_token and auth_header and auth_header.startswith("Bearer "):
        session_token = auth_header.split(" ", 1)[1].strip()

    if not session_token:
        raise AuthenticationError(
            message="Authentication required: No session provided",
            code="UNAUTHENTICATED",
        )

    user = await get_user_from_session_token(db, session_token)
    if not user:
        raise AuthenticationError(
            message="Session expired or invalid. Please sign in again.",
            code="INVALID_SESSION",
        )
    return user


async def get_optional_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> User | None:
    """Optional authentication dependency for endpoints with public + private modes."""
    try:
        return await get_current_user(request, db)
    except AuthenticationError:
        return None


# ──────────────────────────────────────────────────────────────────────────────
# Endpoints
# ──────────────────────────────────────────────────────────────────────────────

@router.get("/providers")
async def list_auth_providers():
    """List configured authentication providers."""
    settings = get_settings()
    return {
        "providers": [
            {
                "id": "google",
                "name": "Google",
                "enabled": bool(settings.GOOGLE_CLIENT_ID),
                "login_url": "/api/v1/auth/google/login",
            }
        ]
    }


@router.get("/google/login")
async def google_login(
    response: Response,
    redirect_uri: str | None = None,
):
    """Initiate PKCE Google OAuth 2.0 login."""
    settings = get_settings()
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise ServiceUnavailableError(
            message="Google OAuth 2.0 is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.",
            code="GOOGLE_OAUTH_NOT_CONFIGURED",
        )

    if redirect_uri and not redirect_uri.startswith(settings.BACKEND_URL):
        raise BadRequestError(
            message="Untrusted redirect_uri blocked.",
            code="UNSAFE_REDIRECT",
        )

    state = generate_secure_token(24)
    nonce = generate_secure_token(24)
    code_verifier = generate_code_verifier()
    code_challenge = generate_code_challenge(code_verifier)

    auth_url = build_google_auth_url(
        state=state,
        nonce=nonce,
        code_challenge=code_challenge,
        redirect_uri=redirect_uri,
    )

    # Store state and code_verifier in short-lived HttpOnly cookies
    response = RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        key="oauth_state",
        value=state,
        httponly=True,
        samesite="lax",
        max_age=600,  # 10 minutes
        path="/api/v1/auth",
    )
    response.set_cookie(
        key="oauth_verifier",
        value=code_verifier,
        httponly=True,
        samesite="lax",
        max_age=600,
        path="/api/v1/auth",
    )
    return response


@router.get("/google/callback")
async def google_callback(
    db: Annotated[AsyncSession, Depends(get_db_session)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    oauth_state: Annotated[str | None, Cookie()] = None,
    oauth_verifier: Annotated[str | None, Cookie()] = None,
):
    """Handle OAuth 2.0 authorization code callback from Google."""
    settings = get_settings()

    if error:
        logger.warning("Google login callback reported error: %s", error)
        return RedirectResponse(
            url=f"{settings.FRONTEND_URL}/login?error={error}",
            status_code=status.HTTP_302_FOUND,
        )

    if not code or not state:
        raise BadRequestError("Missing authorization code or state parameter", code="INVALID_CALLBACK")

    if not oauth_state or state != oauth_state:
        logger.warning("OAuth state mismatch in callback (received %s, cookie %s)", state, oauth_state)
        raise AuthenticationError("OAuth state verification failed. Possible CSRF.", code="CSRF_MISMATCH")

    if not oauth_verifier:
        raise AuthenticationError("PKCE verifier missing from cookie context", code="VERIFIER_MISSING")

    # Exchange code for Google tokens
    token_resp = await exchange_google_code(code, oauth_verifier)
    access_token = token_resp.get("access_token")
    if not access_token:
        raise AuthenticationError("No access token returned from Google", code="NO_ACCESS_TOKEN")

    # Fetch Google user profile
    userinfo = await fetch_google_userinfo(access_token)
    email = userinfo.get("email")
    if not email:
        raise AuthenticationError("Google profile did not contain a verified email", code="EMAIL_MISSING")

    # Provision user and session
    user = await get_or_create_user(
        db=db,
        email=email,
        full_name=userinfo.get("name"),
        picture=userinfo.get("picture"),
        provider_user_id=userinfo.get("sub"),
        access_token=access_token,
        refresh_token=token_resp.get("refresh_token"),
        expires_in=token_resp.get("expires_in"),
    )

    user_session = await create_user_session(db=db, user=user)

    # Redirect to frontend dashboard with secure session cookie set
    redirect_target = f"{settings.FRONTEND_URL}/dashboard"
    response = RedirectResponse(url=redirect_target, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=user_session.session_token,
        httponly=True,
        samesite="lax",
        secure=(settings.ENVIRONMENT == "production"),
        max_age=settings.SESSION_MAX_AGE_SECONDS,
        path="/",
    )
    # Clear temporary oauth cookies
    response.delete_cookie("oauth_state", path="/api/v1/auth")
    response.delete_cookie("oauth_verifier", path="/api/v1/auth")
    return response


@router.get("/me", response_model=UserProfile)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Retrieve the currently authenticated user's profile."""
    return UserProfile(
        id=str(current_user.id),
        email=current_user.email,
        name=current_user.full_name,
        picture=current_user.picture,
        is_active=current_user.is_active,
        is_superuser=current_user.is_superuser,
    )


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Log out current user and invalidate session cookie."""
    settings = get_settings()
    session_token = request.cookies.get(settings.SESSION_COOKIE_NAME)
    if session_token:
        await revoke_session(db, session_token)

    response.delete_cookie(
        key=settings.SESSION_COOKIE_NAME,
        path="/",
    )
    return {"status": "success", "message": "Successfully logged out"}
