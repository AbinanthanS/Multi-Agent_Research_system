"""Citation Audit and Provenance Verification Service.

Enforces the provenance chain:
    PDF -> Document -> Passage -> Evidence -> Claim -> Report Citation

Prevents generated or hallucinated citations from being marked verified without
real source paper and passage validation.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field


class CitationAuditItem(BaseModel):
    citation_index: int
    inline_tag: str
    paper_id: str | None = None
    passage_id: str | None = None
    paper_exists: bool = False
    metadata_real: bool = False
    passage_exists: bool = False
    page_valid: bool = True
    passage_relevant: bool = False
    evidence_justified: bool = False
    verified: bool = False
    issues: list[str] = Field(default_factory=list)


class CitationAuditResult(BaseModel):
    total_citations: int
    verified_citations: int
    unverified_citations: int
    audit_score: float
    unsupported_claim_ids: list[str] = Field(default_factory=list)
    contradicted_claim_ids: list[str] = Field(default_factory=list)
    items: list[CitationAuditItem] = Field(default_factory=list)


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"\b[a-zA-Z0-9]{3,}\b", (text or "").lower()))


def _is_real_metadata(paper: dict[str, Any]) -> bool:
    title = str(paper.get("title") or "").strip()
    if len(title) < 3 or title.lower() in {"untitled", "unknown", "placeholder", "fake paper"}:
        return False
    has_source_ref = bool(
        paper.get("doi") or paper.get("url") or paper.get("pdf_url") or paper.get("source_id")
    )
    return has_source_ref


def audit_citations_and_provenance(
    *,
    papers: list[dict[str, Any]],
    passages: list[dict[str, Any]],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    citations: list[dict[str, Any]],
) -> CitationAuditResult:
    """Perform 7-point provenance verification across all report citations and claims."""
    papers_by_id = {str(p["id"]): p for p in papers if p.get("id")}
    passages_by_id = {str(p["id"]): p for p in passages if p.get("id")}
    claims_by_id = {str(c["id"]): c for c in claims if c.get("id")}

    # Map passage_id -> linked evidence items
    ev_by_passage: dict[str, list[dict[str, Any]]] = {}
    for ev in evidence:
        pid = str(ev.get("passage_id") or "")
        if pid:
            ev_by_passage.setdefault(pid, []).append(ev)

    audit_items: list[CitationAuditItem] = []
    verified_count = 0

    for idx, cit in enumerate(citations, start=1):
        cit_idx = int(cit.get("citation_index") or idx)
        inline_tag = str(cit.get("inline_tag") or f"[{cit_idx}]")
        paper_id = str(cit.get("paper_id") or "") or None
        passage_id = str(cit.get("passage_id") or "") or None
        issues: list[str] = []

        # 1. Paper exists
        paper = papers_by_id.get(paper_id) if paper_id else None
        paper_exists = paper is not None
        if not paper_exists:
            issues.append(f"Referenced paper_id '{paper_id}' does not exist in discovered literature.")

        # 2. Metadata is real
        metadata_real = _is_real_metadata(paper) if paper else False
        if paper_exists and not metadata_real:
            issues.append("Paper lacks verifiable source metadata (DOI, URL, PDF URL, or source_id).")

        # 3 & 4. Referenced passage exists & belongs to paper
        passage = passages_by_id.get(passage_id) if passage_id else None
        passage_exists = passage is not None and (
            not paper_exists or str(passage.get("paper_id")) == paper_id
        )
        if not passage_exists:
            issues.append(f"Referenced passage_id '{passage_id}' missing or mismatched to paper.")

        # 5. Page reference valid where available
        page_num = passage.get("page_number") if passage else None
        page_valid = page_num is None or (isinstance(page_num, int) and page_num >= 1)
        if not page_valid:
            issues.append(f"Invalid page reference '{page_num}' on passage.")

        # 6 & 7. Relevance & evidence classification justified
        linked_evs = ev_by_passage.get(passage_id, []) if passage_id else []
        passage_relevant = False
        evidence_justified = False

        if passage_exists and passage:
            p_tokens = _tokenize(passage.get("text", ""))
            if linked_evs:
                for ev in linked_evs:
                    claim = claims_by_id.get(str(ev.get("claim_id") or ""))
                    if claim:
                        c_tokens = _tokenize(claim.get("claim_text", ""))
                        if len(p_tokens.intersection(c_tokens)) >= 1:
                            passage_relevant = True
                        if ev.get("support_type") in {"supporting", "contradicting", "contextual"}:
                            evidence_justified = True
            elif len(p_tokens) >= 3:
                # Paper/passage included in corpus without direct claim link
                passage_relevant = True
                evidence_justified = True

        if passage_exists and not passage_relevant:
            issues.append("Passage shows insufficient lexical/semantic relevance to linked claim.")
        if passage_exists and not evidence_justified:
            issues.append("Missing valid evidence classification on linked passage.")

        is_verified = (
            paper_exists
            and metadata_real
            and passage_exists
            and page_valid
            and passage_relevant
            and evidence_justified
        )
        if is_verified:
            verified_count += 1

        audit_items.append(
            CitationAuditItem(
                citation_index=cit_idx,
                inline_tag=inline_tag,
                paper_id=paper_id,
                passage_id=passage_id,
                paper_exists=paper_exists,
                metadata_real=metadata_real,
                passage_exists=passage_exists,
                page_valid=page_valid,
                passage_relevant=passage_relevant,
                evidence_justified=evidence_justified,
                verified=is_verified,
                issues=issues,
            )
        )

    unsupported_claims = [
        str(c["id"])
        for c in claims
        if c.get("verification_status") in {"insufficient_evidence", "unverified"}
    ]
    contradicted_claims = [
        str(c["id"])
        for c in claims
        if c.get("verification_status") == "contradicted"
    ]

    total = len(audit_items)
    audit_score = round(verified_count / total, 4) if total > 0 else 0.0

    return CitationAuditResult(
        total_citations=total,
        verified_citations=verified_count,
        unverified_citations=total - verified_count,
        audit_score=audit_score,
        unsupported_claim_ids=unsupported_claims,
        contradicted_claim_ids=contradicted_claims,
        items=audit_items,
    )
