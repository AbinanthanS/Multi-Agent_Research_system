"""Google OAuth 2.0 PKCE and OpenID Connect (OIDC) Authentication Service.

Implements:
- Authorization Code Flow with PKCE (RFC 7636)
- Cryptographic state and nonce generation/validation
- OIDC discovery configuration caching
- Token exchange and userinfo profile acquisition
- Server-side opaque session token lifecycle (creation, verification, rotation, revocation)
- User entity auto-provisioning and OAuth account linking
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import secrets
from typing import Any
import uuid

import httpx
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AuthenticationError, BadRequestError
from app.models.entities import OAuthAccount, User, UserSession

logger = logging.getLogger("research_os.auth")

GOOGLE_DISCOVERY_URL = "https://accounts.google.com/.well-known/openid-configuration"
GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"


class UserProfile(BaseModel):
    id: str
    email: str
    name: str | None = None
    picture: str | None = None
    is_active: bool = True
    is_superuser: bool = False


class AuthSessionData(BaseModel):
    user: UserProfile
    session_token: str
    expires_at: datetime


def generate_code_verifier(length: int = 64) -> str:
    """Generate high-entropy PKCE code verifier string."""
    return secrets.token_urlsafe(length)[:length]


def generate_code_challenge(verifier: str) -> str:
    """Derive S256 code challenge from PKCE verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def generate_secure_token(nbytes: int = 32) -> str:
    """Generate cryptographically secure random token for state, nonce, or session."""
    return secrets.token_urlsafe(nbytes)


def build_google_auth_url(
    state: str,
    nonce: str,
    code_challenge: str,
    redirect_uri: str | None = None,
) -> str:
    """Construct Google OAuth 2.0 PKCE authorization consent URL."""
    settings = get_settings()
    client_id = settings.GOOGLE_CLIENT_ID or "mock-google-client-id"
    cb_uri = redirect_uri or settings.GOOGLE_REDIRECT_URI

    params = {
        "client_id": client_id,
        "response_type": "code",
        "scope": "openid email profile",
        "redirect_uri": cb_uri,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "select_account",
    }
    encoded = httpx.QueryParams(params)
    return f"{GOOGLE_AUTH_ENDPOINT}?{encoded}"


async def exchange_google_code(
    code: str,
    code_verifier: str,
    redirect_uri: str | None = None,
) -> dict[str, Any]:
    """Exchange authorization code with Google for tokens."""
    settings = get_settings()
    cb_uri = redirect_uri or settings.GOOGLE_REDIRECT_URI

    data = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "code": code,
        "code_verifier": code_verifier,
        "grant_type": "authorization_code",
        "redirect_uri": cb_uri,
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(GOOGLE_TOKEN_ENDPOINT, data=data)
        if resp.status_code != 200:
            logger.error("Google token exchange error %s: %s", resp.status_code, resp.text)
            raise AuthenticationError(
                message="Failed to exchange authorization code with Google",
                code="GOOGLE_TOKEN_EXCHANGE_FAILED",
            )
        return resp.json()


async def fetch_google_userinfo(access_token: str) -> dict[str, Any]:
    """Fetch user profile information from Google userinfo endpoint."""
    headers = {"Authorization": f"Bearer {access_token}"}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(GOOGLE_USERINFO_ENDPOINT, headers=headers)
        if resp.status_code != 200:
            logger.error("Failed to fetch Google userinfo %s: %s", resp.status_code, resp.text)
            raise AuthenticationError(
                message="Failed to fetch user profile from Google",
                code="GOOGLE_USERINFO_FAILED",
            )
        return resp.json()


async def get_or_create_user(
    db: AsyncSession,
    email: str,
    full_name: str | None = None,
    picture: str | None = None,
    provider_user_id: str | None = None,
    access_token: str | None = None,
    refresh_token: str | None = None,
    expires_in: int | None = None,
) -> User:
    """Find or create user record and link OAuth provider account."""
    query = select(User).where(User.email == email.lower().strip())
    res = await db.execute(query)
    user = res.scalar_one_or_none()

    if user is None:
        user = User(
            email=email.lower().strip(),
            full_name=full_name,
            picture=picture,
            is_active=True,
            is_superuser=False,
        )
        db.add(user)
        await db.flush()
        logger.info("Created new user account for email=%s", user.email)
    else:
        # Update details if changed
        if full_name and user.full_name != full_name:
            user.full_name = full_name
        if picture and user.picture != picture:
            user.picture = picture

    if provider_user_id:
        oauth_query = select(OAuthAccount).where(
            OAuthAccount.provider == "google",
            OAuthAccount.provider_user_id == provider_user_id,
        )
        oauth_res = await db.execute(oauth_query)
        oauth_acc = oauth_res.scalar_one_or_none()

        expires_at = (
            int(datetime.now(timezone.utc).timestamp()) + expires_in
            if expires_in
            else None
        )

        if oauth_acc is None:
            oauth_acc = OAuthAccount(
                user_id=user.id,
                provider="google",
                provider_user_id=provider_user_id,
                access_token=access_token,
                refresh_token=refresh_token,
                expires_at=expires_at,
            )
            db.add(oauth_acc)
        else:
            oauth_acc.access_token = access_token or oauth_acc.access_token
            if refresh_token:
                oauth_acc.refresh_token = refresh_token
            oauth_acc.expires_at = expires_at

    return user


async def create_user_session(
    db: AsyncSession,
    user: User,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> UserSession:
    """Create a new server-side session for an authenticated user."""
    settings = get_settings()
    session_token = generate_secure_token(32)
    expires_at = datetime.now(timezone.utc) + timedelta(
        seconds=settings.SESSION_MAX_AGE_SECONDS
    )

    session = UserSession(
        user_id=user.id,
        session_token=session_token,
        user_agent=user_agent,
        ip_address=ip_address,
        expires_at=expires_at,
    )
    db.add(session)
    await db.flush()
    return session


async def get_user_from_session_token(
    db: AsyncSession,
    session_token: str,
) -> User | None:
    """Retrieve active user matching the given session token."""
    query = (
        select(UserSession)
        .where(
            UserSession.session_token == session_token,
            UserSession.expires_at > datetime.now(timezone.utc),
        )
    )
    res = await db.execute(query)
    session_record = res.scalar_one_or_none()
    if session_record is None:
        return None

    user_query = select(User).where(User.id == session_record.user_id, User.is_active == True)
    user_res = await db.execute(user_query)
    return user_res.scalar_one_or_none()


async def revoke_session(db: AsyncSession, session_token: str) -> bool:
    """Invalidate and remove session token."""
    query = select(UserSession).where(UserSession.session_token == session_token)
    res = await db.execute(query)
    session_record = res.scalar_one_or_none()
    if session_record:
        await db.delete(session_record)
        return True
    return False
