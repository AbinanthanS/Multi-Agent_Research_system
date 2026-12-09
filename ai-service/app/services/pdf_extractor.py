"""Safe PDF downloader and text extractor service.

Provides SSRF-hardened streaming PDF downloads with chunk-level byte counting,
MIME/magic-header validation, and in-memory text extraction using PyMuPDF.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
import pymupdf

from app.core.config import get_settings
from app.core.errors import BadRequestError

logger = logging.getLogger("ai_service.pdf_extractor")

# Common academic section header patterns
SECTION_PATTERN = re.compile(
    r"^(?:\d+[\.\s]+)?(abstract|introduction|related\s+work|background|"
    r"methodology|methods|system\s+design|architecture|implementation|"
    r"evaluation|experiments|results|discussion|limitations|conclusion|references)$",
    re.IGNORECASE,
)

_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "metadata.google.internal"}
_MAX_REDIRECTS = 5


def _is_unsafe_ip(ip_str: str) -> bool:
    """Return True if IP address is private, loopback, link-local, multicast, or reserved."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_safe_pdf_url(url: str) -> str:
    """Validate URL scheme and block SSRF targets (localhost, metadata, private IPs)."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise BadRequestError(
            f"Unsupported PDF URL scheme '{parsed.scheme}'. Only HTTP/HTTPS allowed.",
            code="UNSAFE_PDF_URL",
        )
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise BadRequestError("PDF URL is missing a valid hostname.", code="UNSAFE_PDF_URL")

    if (
        hostname in _BLOCKED_HOSTNAMES
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise BadRequestError(
            f"Unsafe PDF host '{hostname}' blocked by SSRF policy.",
            code="SSRF_BLOCKED",
        )

    # Check literal IP first
    try:
        ipaddress.ip_address(hostname)
        if _is_unsafe_ip(hostname):
            raise BadRequestError(
                f"Unsafe IP address '{hostname}' blocked by SSRF policy.",
                code="SSRF_BLOCKED",
            )
        return url
    except ValueError:
        pass

    # Resolve DNS if reachable and ensure no resolved IP points to internal networks
    try:
        addr_info = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
        for item in addr_info:
            resolved_ip = item[4][0]
            if _is_unsafe_ip(resolved_ip):
                raise BadRequestError(
                    f"Host '{hostname}' resolved to blocked internal IP.",
                    code="SSRF_BLOCKED",
                )
    except socket.gaierror:
        # Allow network layer (or test mocks) to handle unresolvable hostnames
        pass

    return url


async def download_pdf_safely(
    url: str,
    max_size_bytes: int | None = None,
    timeout_secs: float | None = None,
) -> bytes:
    """Download a PDF stream with SSRF protection, MIME checks, and byte limits.

    Raises:
        BadRequestError: If URL is unsafe, payload exceeds size limits, or content is not a PDF.
    """
    settings = get_settings()
    max_bytes = max_size_bytes or settings.max_pdf_size_bytes
    timeout = timeout_secs or settings.download_timeout_secs

    current_url = validate_safe_pdf_url(url)

    ua_repo = "https://github.com/AbinanthanS/Multi-Agent_Research_system"
    headers = {
        "User-Agent": f"ResearchOS/1.0 (+{ua_repo}; academic research)",
        "Accept": "application/pdf,*/*",
    }

    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            for _hop in range(_MAX_REDIRECTS + 1):
                async with client.stream("GET", current_url, headers=headers) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise BadRequestError(
                                f"Redirect response missing Location header from {current_url}"
                            )
                        current_url = validate_safe_pdf_url(urljoin(current_url, location))
                        continue

                    if response.status_code >= 400:
                        raise BadRequestError(
                            f"Failed to fetch PDF from {current_url}: HTTP {response.status_code}"
                        )

                    # Check Content-Length if provided by server
                    content_length = response.headers.get("content-length")
                    if content_length:
                        try:
                            expected_bytes = int(content_length)
                            if expected_bytes > max_bytes:
                                raise BadRequestError(
                                    f"PDF size ({expected_bytes} bytes) exceeds limit "
                                    f"({max_bytes} bytes)"
                                )
                        except ValueError:
                            pass

                    content_type = (response.headers.get("content-type") or "").lower()
                    if content_type and not any(
                        allowed in content_type
                        for allowed in ("application/pdf", "application/octet-stream", "binary/octet-stream")
                    ):
                        raise BadRequestError(
                            f"Unexpected content-type '{content_type}' for PDF download",
                            code="INVALID_PDF_MIME",
                        )

                    # Stream and enforce running byte limit
                    chunks: list[bytes] = []
                    total_bytes = 0

                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        total_bytes += len(chunk)
                        if total_bytes > max_bytes:
                            raise BadRequestError(
                                f"PDF download exceeded limit of {max_bytes} bytes"
                            )
                        chunks.append(chunk)

                    pdf_data = b"".join(chunks)
                    if not pdf_data.lstrip().startswith(b"%PDF-"):
                        raise BadRequestError(
                            "Downloaded payload is not a valid PDF document (missing %PDF- header).",
                            code="INVALID_PDF_SIGNATURE",
                        )

                    logger.info(
                        "Downloaded PDF successfully from %s (%d bytes)",
                        current_url,
                        total_bytes,
                    )
                    return pdf_data

            raise BadRequestError(
                f"Exceeded maximum redirects ({_MAX_REDIRECTS}) while downloading PDF",
                code="TOO_MANY_REDIRECTS",
            )

    except httpx.RequestError as exc:
        logger.warning("Network error downloading PDF from %s: %s", current_url, exc)
        raise BadRequestError(f"Network error downloading PDF: {exc}") from exc


def extract_pdf_pages_and_sections(
    pdf_bytes: bytes,
) -> list[dict[str, Any]]:
    """Extract text pages and detected section headers from in-memory PDF bytes.

    Returns a list of dicts with keys:
        - page_number: int (1-indexed)
        - section: str
        - text: str
    """
    if not pdf_bytes:
        return []

    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        logger.warning("Failed to parse PDF bytes: %s", exc)
        return []

    extracted: list[dict[str, Any]] = []
    current_section = "Introduction"

    for page_idx in range(len(doc)):
        page = doc[page_idx]
        page_number = page_idx + 1

        blocks = page.get_text("blocks")
        page_paragraphs: list[str] = []

        for block in blocks:
            if len(block) >= 5 and block[4]:
                raw_text = block[4].strip()
                if not raw_text:
                    continue

                lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
                if not lines:
                    continue

                first_line = lines[0]
                if len(first_line) < 50 and SECTION_PATTERN.match(first_line):
                    current_section = first_line.title()
                    body_lines = lines[1:]
                    if body_lines:
                        page_paragraphs.append("\n".join(body_lines))
                else:
                    page_paragraphs.append(raw_text)

        full_page_text = "\n\n".join(page_paragraphs).strip().replace("\x00", "")
        if full_page_text:
            extracted.append(
                {
                    "page_number": page_number,
                    "section": current_section.replace("\x00", ""),
                    "text": full_page_text,
                }
            )

    doc.close()
    return extracted
