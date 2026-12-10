"""
Embeddings Interface and Implementations for Arya.

Provides deterministic, dependency-free routing vectors for hosted Arya.
"""

from __future__ import annotations

import abc
import hashlib
import math
import re
from typing import List, Sequence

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


_default_embedder = HashEmbedder()


def get_embedder() -> BaseEmbedder:
    """Hosted routing uses a deterministic vectorizer with no model weights."""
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
