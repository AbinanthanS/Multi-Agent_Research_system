from app.providers.arxiv import search_arxiv
from app.providers.discovery import (
    DiscoveryFilters,
    DiscoveryResult,
    NormalizedPaper,
    deduplicate_and_rank_papers,
    discover_papers,
    normalize_doi,
    paper_identity,
)
from app.providers.http import ProviderError
from app.providers.openalex import search_openalex
from app.providers.semantic_scholar import search_semantic_scholar

__all__ = [
    "ProviderError",
    "search_arxiv",
    "search_semantic_scholar",
    "search_openalex",
    "DiscoveryFilters",
    "DiscoveryResult",
    "NormalizedPaper",
    "discover_papers",
    "deduplicate_and_rank_papers",
    "normalize_doi",
    "paper_identity",
]
