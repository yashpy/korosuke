"""Hybrid retrieval: BM25 (lexical) + embeddings (semantic), fused per label."""
import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from .embeddings import Embedder

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = {
    "a", "an", "the", "to", "of", "for", "me", "my", "i", "please", "can", "you", "could",
    "would", "will", "is", "are", "it", "and", "do", "want", "need", "like", "hey", "ok", "okay",
}


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 5 and w.endswith("ing"):
        return w[:-3]
    if len(w) > 4 and w.endswith("ed") and not w.endswith("eed"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOP]


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.lens = [len(d) for d in docs]
        self.avgdl = (sum(self.lens) / self.n) if self.n else 1.0
        self.tf = [Counter(d) for d in docs]
        df = Counter(t for d in docs for t in set(d))
        self.idf = {t: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: list[str]) -> np.ndarray:
        out = np.zeros(self.n, dtype=np.float32)
        for i, tf in enumerate(self.tf):
            norm = self.k1 * (1 - self.b + self.b * self.lens[i] / (self.avgdl or 1.0))
            for t in query:
                f = tf.get(t)
                if f:
                    out[i] += self.idf[t] * f * (self.k1 + 1) / (f + norm)
        return out


@dataclass
class Match:
    label: str
    score: float
    semantic: float
    lexical: float
    example: str


class HybridIndex:
    """Index of (label, example_text). search() returns best example per label, fused score in [0, 1].

    lexical  = bm25 / max_bm25 * query_coverage   (weak single-word overlaps get penalised)
    semantic = cosine rescaled above the embedder's "unrelated" floor
    score    = w * semantic + (1 - w) * lexical
    """

    def __init__(self, items: list[tuple[str, str]], embedder: Embedder, semantic_weight: float = 0.6):
        if not items:
            raise ValueError("HybridIndex needs at least one item")
        self.labels = [label for label, _ in items]
        self.texts = [text for _, text in items]
        self.tokens = [tokenize(t) for t in self.texts]
        self.token_sets = [set(t) for t in self.tokens]
        self.bm25 = BM25(self.tokens)
        self.embedder = embedder
        self.vectors = embedder.embed_documents(self.texts)
        self.w = semantic_weight

    def _lexical(self, query: str) -> np.ndarray:
        q = tokenize(query)
        bm = self.bm25.scores(q)
        top = float(bm.max()) if bm.size else 0.0
        qset = set(q)
        if top <= 0 or not qset:
            return np.zeros(len(self.texts), dtype=np.float32)
        cov = np.array([len(qset & s) / len(qset) for s in self.token_sets], dtype=np.float32)
        return bm / top * cov

    def _semantic(self, query: str) -> np.ndarray:
        q = self.embedder.embed_query(query)
        with np.errstate(all="ignore"):  # numpy+Accelerate on macOS emits spurious matmul FP warnings
            cos = self.vectors @ q
        cos = np.nan_to_num(cos)
        floor = self.embedder.similarity_floor
        return np.clip((cos - floor) / (1 - floor), 0.0, 1.0)

    def search(self, query: str, top_k: int = 3) -> list[Match]:
        lex, sem = self._lexical(query), self._semantic(query)
        fused = self.w * sem + (1 - self.w) * lex
        best: dict[str, Match] = {}
        for i in np.argsort(-fused):
            label = self.labels[i]
            if label not in best:
                best[label] = Match(label, float(fused[i]), float(sem[i]), float(lex[i]), self.texts[i])
        return sorted(best.values(), key=lambda m: m.score, reverse=True)[:top_k]
