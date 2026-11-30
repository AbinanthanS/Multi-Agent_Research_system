"""Unit and integration tests for Google OAuth 2.0 PKCE / OIDC logic."""

import hashlib
import base64
import pytest
from app.services.auth_service import (
    generate_code_verifier,
    generate_code_challenge,
    generate_secure_token,
    build_google_auth_url,
)


def test_pkce_code_verifier_and_challenge():
    """Verify that PKCE code verifier and challenge adhere to RFC 7636."""
    verifier = generate_code_verifier(64)
    assert len(verifier) == 64

    challenge = generate_code_challenge(verifier)
    assert len(challenge) > 0
    assert "=" not in challenge  # Unpadded base64url

    # Verify deterministic calculation
    expected_digest = hashlib.sha256(verifier.encode("ascii")).digest()
    expected_challenge = base64.urlsafe_b64encode(expected_digest).decode("ascii").rstrip("=")
    assert challenge == expected_challenge


def test_build_google_auth_url():
    """Verify Google OAuth authorization URL construction."""
    state = generate_secure_token()
    nonce = generate_secure_token()
    verifier = generate_code_verifier()
    challenge = generate_code_challenge(verifier)

    url = build_google_auth_url(state, nonce, challenge)
    assert "https://accounts.google.com/o/oauth2/v2/auth" in url
    assert f"state={state}" in url
    assert f"nonce={nonce}" in url
    assert f"code_challenge={challenge}" in url
    assert "code_challenge_method=S256" in url
    assert "response_type=code" in url
