"""Shared HTTP client utilities for academic literature providers."""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("research_os.providers.http")

DEFAULT_USER_AGENT = (
    "ResearchOS/1.0 (academic-multi-agent-research; mailto:contact@researchos.org)"
)


class ProviderError(Exception):
    """Normalized exception raised when an academic provider fails."""

    def __init__(self, provider: str, message: str, status_code: int | None = None):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.message = message
        self.status_code = status_code


async def fetch_provider_response(
    url: str,
    *,
    provider: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout_secs: float = 20.0,
) -> httpx.Response:
    """Execute a bounded async GET request against an academic API provider."""
    req_headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        **(headers or {}),
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_secs, follow_redirects=True) as client:
            response = await client.get(url, params=params, headers=req_headers)
    except httpx.TimeoutException as exc:
        raise ProviderError(provider, "request timed out") from exc
    except httpx.RequestError as exc:
        raise ProviderError(provider, f"network request failed: {exc}") from exc

    if response.status_code == 429:
        raise ProviderError(
            provider,
            "rate-limited (HTTP 429). Configure an API key for higher rate limits.",
            status_code=429,
        )
    if response.status_code >= 400:
        raise ProviderError(
            provider,
            f"returned HTTP {response.status_code}",
            status_code=response.status_code,
        )
    return response
