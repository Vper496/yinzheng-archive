"""Local BM25 retrieval for stored legal references and material text.

Vector search is unavailable. Law hits retain source/version metadata and are
marked unverified until an authority review is recorded outside this module.
SearchLog persistence remains the caller's responsibility.
"""
from .bm25 import BM25Index, tokenize
from .law_store import AmbiguousLawArticleIdError, LawIndex, default_law_paths, load_law_articles
from .vector_backend import VectorBackendDisabledError, get_vector_backend, vector_backend_status

__all__ = [
    "BM25Index",
    "tokenize",
    "LawIndex",
    "AmbiguousLawArticleIdError",
    "default_law_paths",
    "load_law_articles",
    "VectorBackendDisabledError",
    "get_vector_backend",
    "vector_backend_status",
]
