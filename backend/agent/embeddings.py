"""
Embeddings Interface and Implementations for Arya.

Provides semantic local embeddings with a deterministic hash fallback.
"""

from __future__ import annotations

import abc
import hashlib
import logging
import math
import os
import re
from typing import List, Optional, Sequence

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_DIM = 384
_TOKEN_RE = re.compile(r"[a-z0-9_]+", re.IGNORECASE)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute cosine similarity between two numeric vectors."""
    if len(a) == 0 or len(b) == 0 or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))


class BaseEmbedder(abc.ABC):
    """Abstract base class for text embedders."""

    @abc.abstractmethod
    def embed_text(self, text: str) -> List[float]:
        """Embed a single text string into a vector."""
        pass

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Embed a list of text strings."""
        return [self.embed_text(t) for t in texts]


class HashEmbedder(BaseEmbedder):
    """
    Deterministic hashed bag-of-words vectorizer.
    Guarantees zero-dependency, reproducible routing embeddings.
    """

    def __init__(self, dim: int = DEFAULT_EMBEDDING_DIM):
        self.dim = dim

    def _tokenize(self, text: str) -> List[str]:
        return [t.lower() for t in _TOKEN_RE.findall(text or "") if len(t) > 1]

    def _hash_to_index(self, token: str) -> int:
        h = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return int(h[:8], 16) % self.dim

    def embed_text(self, text: str) -> List[float]:
        vec = [0.0] * self.dim
        tokens = self._tokenize(text)
        if not tokens:
            return vec

        for t in tokens:
            idx = self._hash_to_index(t)
            vec[idx] += 1.0

        # L2 normalize
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0.0:
            vec = [x / norm for x in vec]
        return vec


class ProviderEmbedder(BaseEmbedder):
    """Compatibility alias for the previously configured but unavailable backend."""

    def __init__(self, fallback: Optional[BaseEmbedder] = None):
        self.fallback = fallback or HashEmbedder()

    def embed_text(self, text: str) -> List[float]:
        logger.warning(
            "The provider embedding backend is not implemented; using hash embeddings."
        )
        return self.fallback.embed_text(text)


class SentenceTransformerEmbedder(BaseEmbedder):
    """Local semantic embeddings from a Sentence Transformers model."""

    def __init__(self, model_name: Optional[str] = None):
        self.model_name = model_name or os.environ.get(
            "ARYA_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
        )
        self.fallback = HashEmbedder()
        self._model = None
        self._failed = False

    def _load_model(self):
        if self._model is not None:
            return self._model
        if self._failed:
            return None
        try:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
        except Exception:
            self._failed = True
            logger.exception(
                "Could not load embedding model %r; falling back to hash embeddings.",
                self.model_name,
            )
        return self._model

    def embed_text(self, text: str) -> List[float]:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        model = self._load_model()
        if model is None:
            return self.fallback.embed_batch(texts)
        try:
            vectors = model.encode(
                texts,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
            return [[float(value) for value in vector] for vector in vectors]
        except Exception:
            self._failed = True
            logger.exception(
                "Embedding model %r failed; falling back to hash embeddings.",
                self.model_name,
            )
            return self.fallback.embed_batch(texts)


_default_embedder: Optional[BaseEmbedder] = None


def get_embedder() -> BaseEmbedder:
    """Return configured embedder instance."""
    global _default_embedder
    if _default_embedder is None:
        backend = os.environ.get("ARYA_EMBEDDING_BACKEND", "sentence_transformers").lower().strip()
        if backend == "hash":
            _default_embedder = HashEmbedder()
        elif backend in {"sentence_transformers", "sentence-transformers"}:
            _default_embedder = SentenceTransformerEmbedder()
        elif backend == "provider":
            _default_embedder = ProviderEmbedder()
        else:
            raise ValueError(
                "ARYA_EMBEDDING_BACKEND must be 'sentence_transformers' or 'hash'."
            )
    return _default_embedder


def embed(text: str, dim: int = DEFAULT_EMBEDDING_DIM) -> List[float]:
    """Top-level convenience embedding function."""
    embedder = get_embedder()
    if isinstance(embedder, HashEmbedder) and embedder.dim != dim:
        return HashEmbedder(dim=dim).embed_text(text)
    return embedder.embed_text(text)


def embed_batch(texts: List[str], dim: int = DEFAULT_EMBEDDING_DIM) -> List[List[float]]:
    """Embed a batch while keeping deterministic hash dimensions configurable."""
    embedder = get_embedder()
    if isinstance(embedder, HashEmbedder) and embedder.dim != dim:
        embedder = HashEmbedder(dim=dim)
    return embedder.embed_batch(texts)
