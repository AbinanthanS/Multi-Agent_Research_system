"""Shared pytest fixtures ensuring zero live Gemini API calls during unit/integration tests."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.llm.gemini_client import gemini_client


@pytest.fixture(autouse=True)
def isolate_gemini_client():
    """Ensure the global gemini_client is offline/unconfigured unless explicitly mocked in a test."""
    original_override = gemini_client._settings_override
    gemini_client.reset_client()
    gemini_client._settings_override = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        GEMINI_API_KEY=None,
    )
    try:
        yield
    finally:
        gemini_client.reset_client()
        gemini_client._settings_override = original_override
