"""Pluggable 100% local embedding engine (Zero-Download default + optional Local HTTP/ONNX).

Default `HybridLocalEmbedder`:
  - Produces 384-dim L2-normalized float32 dense vectors in <0.5 ms per text using NumPy.
  - Combines:
      (1) Word unigrams + bigrams with lightweight IT/EN morphological normalization
          and domain concept bridges (without conflating distinct technologies).
      (2) Character 3-grams and 4-grams (captures inflections, typos, cognates).
      (3) Exact technical identifier preservation (`snake_case`, `ERR_*`, paths).
  - Zero cloud calls, zero PyTorch/download dependencies, deterministic across runs.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from typing import Protocol, Sequence

import numpy as np

from .types import TemporalMode

EMBED_DIM = 384

_WORD_RE = re.compile(r"[A-Za-z0-9_À-ÖØ-öø-ÿ][A-Za-z0-9_./:-À-ÖØ-öø-ÿ]*", re.UNICODE)
_IDENT_RE = re.compile(
    r"\b(?:[A-Z]{2,}_[A-Z0-9_]{2,}|[a-z]+_[a-z0-9_]+|[a-z]+[A-Z][A-Za-z0-9]+|0x[0-9a-fA-F]+|v\d+\.\d+(?:\.\d+)?)\b"
    r"|(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,8})"
)

# An image pasted as text, a key, a minified line: one "word" of thousands of characters. Nothing in it is worth
# remembering, and the patterns that read the text take minutes on it.
_BLOB_CHARS = "A-Za-z0-9_./+#:=%&-"
_BLOB_RE = re.compile(rf"(?<![{_BLOB_CHARS}])([{_BLOB_CHARS}]{{80}})[{_BLOB_CHARS}]{{170,}}")


def without_blobs(text: str) -> str:
    """The text with every endless word cut to its beginning."""
    return _BLOB_RE.sub(r"\1…", text)


_STOPWORDS: frozenset[str] = frozenset({
    # Italian
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "di", "del", "dello", "della",
    "dei", "degli", "delle", "a", "al", "allo", "alla", "ai", "agli", "alle", "da", "dal",
    "dallo", "dalla", "in", "nel", "nello", "nella", "nei", "negli", "nelle", "con", "su",
    "sul", "sullo", "sulla", "per", "tra", "fra", "che", "chi", "cui", "e", "ed", "o", "od",
    "ma", "se", "non", "piu", "anche", "come", "sono", "sei", "era", "essere", "avere", "ha",
    "ho", "abbiamo", "hanno", "questo", "questa", "questi", "queste", "quello", "quella",
    "tutto", "tutta", "tutti", "molto", "qui", "ora", "adesso", "cosa", "quale", "quali",
    "fare", "fatto", "puo", "posso", "dobbiamo", "deve", "stiamo", "eravamo", "suo", "sua",
    # English
    "the", "a", "an", "of", "to", "in", "for", "on", "with", "at", "by", "from", "as", "is",
    "are", "was", "were", "be", "been", "being", "have", "has", "had", "do", "does", "did",
    "and", "or", "but", "if", "then", "that", "this", "these", "those", "it", "its", "we",
    "you", "they", "what", "which", "who", "how", "when", "where", "why", "all", "any",
    "can", "will", "should", "must", "not", "no", "into", "about", "our", "your", "their",
})

# High-value bilingual concept bridges (kept narrow so distinct tech choices stay orthogonal).
_CONCEPT_MAP: dict[str, tuple[str, ...]] = {
    "db": ("database", "storage"),
    "database": ("db", "storage"),
    "datastore": ("database", "storage"),
    "sqlite": ("database",),
    "sqlite3": ("sqlite", "database"),
    "postgres": ("postgresql", "database"),
    "postgresql": ("postgres", "database"),
    "pg": ("postgresql", "database"),
    "duckdb": ("database",),
    "mysql": ("database",),
    "mongodb": ("database",),
    "redis": ("cache", "broker"),
    "valkey": ("cache", "broker"),
    "memcached": ("cache",),
    "auth": ("authentication", "security"),
    "autenticazione": ("authentication", "auth", "security"),
    "authentication": ("auth", "security"),
    "autorizzazione": ("authorization", "auth", "security"),
    "jwt": ("token", "auth"),
    "oauth": ("auth", "security"),
    "oauth2": ("oauth", "auth"),
    "paseto": ("token", "auth"),
    "passkey": ("auth", "security"),
    "webauthn": ("passkey", "auth"),
    "vincolo": ("constraint", "requirement"),
    "vincoli": ("constraint", "requirement"),
    "requisito": ("requirement", "constraint"),
    "requisiti": ("requirement", "constraint"),
    "obiettivo": ("goal", "task"),
    "scopo": ("goal", "task"),
    "decisione": ("decision",),
    "decisioni": ("decision",),
    "latenza": ("latency", "performance"),
    "velocita": ("speed", "performance"),
    "sicurezza": ("security",),
    "crittografia": ("encryption", "security"),
    "cifratura": ("encryption", "security"),
    "coda": ("queue", "broker"),
    "messaggi": ("queue", "messaging"),
    "kafka": ("queue", "broker"),
    "rabbitmq": ("queue", "broker"),
    "nats": ("queue", "broker"),
    "celery": ("worker", "queue"),
    "server": ("service", "backend"),
    "servizio": ("service",),
    "microservizio": ("service",),
    "client": ("frontend",),
    "interfaccia": ("ui", "frontend"),
    "errore": ("error", "bug"),
    "bug": ("error",),
    "crash": ("error",),
    "backup": ("persistence", "snapshot"),
    "migrazione": ("migration",),
    "deploy": ("deployment", "infra"),
    "distribuzione": ("deployment", "infra"),
    "docker": ("container", "deployment"),
    "kubernetes": ("k8s", "container", "deployment"),
    "k8s": ("kubernetes", "container", "deployment"),
    "locale": ("local", "offline"),
    "offline": ("local",),
    "cloud": ("remote",),
    "modello": ("model", "llm"),
    "token": ("tokens", "budget"),
    "contesto": ("context",),
    "memoria": ("memory",),
    "grafo": ("graph",),
}

_HISTORICAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(prima\s+di|in\s+origine|inizialmente|all['’]inizio|precedente|precedentemente|vecchi[oaie]|storico|cronologia|che\s+cosa\s+usavamo\s+prima|cosa\s+usavamo\s+prima|cosa\s+abbiamo\s+sostituito|da\s+cosa\s+siamo\s+passati)\b", re.IGNORECASE),
    re.compile(r"\b(previously|originally|initially|before\s+switching|used\s+to\s+use|prior\s+to|old\s+(?:database|stack|auth|version|choice|requirement)|deprecated|superseded|history\s+of|what\s+did\s+we\s+replace)\b", re.IGNORECASE),
)


def detect_temporal_intent(query: str) -> TemporalMode:
    """Detect whether a query explicitly asks for historical/superseded state."""
    for pat in _HISTORICAL_PATTERNS:
        if pat.search(query):
            return "historical"
    return "current"


def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_token(raw: str) -> str:
    clean = strip_accents(raw.lower()).strip(".,;:!?\"'()[]{}")
    if len(clean) <= 3:
        return clean
    # Lightweight safe IT/EN suffix folding (never strips short roots or identifiers with _)
    if "_" not in clean and "/" not in clean and "." not in clean:
        for suf in ("zione", "zioni", "mento", "menti", "izzare", "azione", "azioni", "ing", "tion", "tions", "ment", "ness"):
            if clean.endswith(suf) and len(clean) - len(suf) >= 4:
                return clean[: -len(suf)]
    return clean


def extract_identifiers(text: str) -> list[str]:
    """Extract exact code symbols, error codes, file paths, hex codes, versions."""
    seen: set[str] = set()
    out: list[str] = []
    for m in _IDENT_RE.finditer(without_blobs(text)):
        tok = m.group(0).strip(".,;:()[]{}\"'")
        if len(tok) >= 3 and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def _hash_bucket_sign(feature: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    val = int.from_bytes(digest, "little")
    bucket = val % dim
    sign = 1.0 if ((val >> 32) & 1) == 0 else -1.0
    return bucket, sign


class LocalEmbedder(Protocol):
    dim: int

    def embed(self, text: str) -> np.ndarray: ...

    def embed_batch(self, texts: Sequence[str]) -> np.ndarray: ...


def embed_query_text(embedder: LocalEmbedder, query: str) -> np.ndarray:
    """Use E5 asymmetric query prefix if supported by neural embedder, else embed()."""
    fn = getattr(embedder, "embed_query", None)
    if callable(fn):
        return fn(query)
    return embedder.embed(query)


def calibrate_cosine(raw_cos: float, embedder: LocalEmbedder) -> float:
    """Rescale anisotropic neural cosine ranges (e.g., E5 [0.74, 0.93]) into [0.0, 1.0]."""
    if getattr(embedder, "is_neural", False):
        return max(0.0, min(1.0, (float(raw_cos) - 0.74) / 0.19))
    return max(0.0, min(1.0, float(raw_cos)))


class HybridLocalEmbedder:
    """Deterministic zero-download dense embedder (384-dim float32, L2-normalized)."""

    def __init__(self, dim: int = EMBED_DIM) -> None:
        self.dim = dim
        self.is_neural = False
        self.model_name = "hybrid-local-384"
        self._doc_count = 0
        self._df: dict[str, int] = {}

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed(text)

    def observe_document(self, text: str) -> None:
        """Update online IDF statistics (non-destructive, thread-safe enough for local use)."""
        self._doc_count += 1
        seen: set[str] = set()
        for raw in _WORD_RE.findall(text):
            tok = normalize_token(raw)
            if tok and tok not in _STOPWORDS and len(tok) >= 2:
                seen.add(tok)
        for tok in seen:
            self._df[tok] = self._df.get(tok, 0) + 1

    def _idf(self, term: str) -> float:
        if self._doc_count < 3:
            return 1.0
        df = self._df.get(term, 0)
        return math.log((self._doc_count + 1.5) / (df + 1.0)) + 1.0

    def embed(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        if not text or not text.strip():
            return vec

        raw_words = _WORD_RE.findall(text)
        terms: list[str] = []
        for raw in raw_words:
            low = strip_accents(raw.lower()).strip(".,;:!?\"'()[]{}")
            if not low or len(low) < 2:
                continue
            if low in _STOPWORDS:
                continue
            norm = normalize_token(low)
            terms.append(norm)

            # 1. Exact & normalized word feature (highest weight)
            w_idf = self._idf(norm)
            for feat, weight in ((f"w:{low}", 1.6 * w_idf), (f"n:{norm}", 1.3 * w_idf)):
                b, s = _hash_bucket_sign(feat, self.dim)
                vec[b] += s * weight

            # 2. Narrow bilingual concept expansion (smaller weight to preserve specificity)
            for concept in _CONCEPT_MAP.get(low, ()) or _CONCEPT_MAP.get(norm, ()):
                b, s = _hash_bucket_sign(f"c:{concept}", self.dim)
                vec[b] += s * 0.65

            # 3. Character 3-grams and 4-grams for inflection/typo/cognate resilience
            padded = f"<{low}>"
            if len(padded) >= 4:
                for n_gram, weight in ((3, 0.34), (4, 0.42)):
                    for i in range(0, len(padded) - n_gram + 1):
                        g = padded[i : i + n_gram]
                        b, s = _hash_bucket_sign(f"g{n_gram}:{g}", self.dim)
                        vec[b] += s * weight

        # 4. Word bigrams for multi-word phrase semantics
        for i in range(len(terms) - 1):
            bg = f"bg:{terms[i]}_{terms[i + 1]}"
            b, s = _hash_bucket_sign(bg, self.dim)
            vec[b] += s * 0.95

        # 5. Exact technical identifiers (double-hashed into dedicated weight band)
        for ident in extract_identifiers(text):
            for salt in ("id1", "id2"):
                b, s = _hash_bucket_sign(f"{salt}:{ident.lower()}", self.dim)
                vec[b] += s * 2.2

        norm_val = float(np.linalg.norm(vec))
        if norm_val > 1e-9:
            vec /= norm_val
        return vec

    def embed_batch(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.vstack([self.embed(t) for t in texts])


def vec_to_blob(vec: np.ndarray) -> bytes:
    arr = np.asarray(vec, dtype=np.float32)
    return arr.tobytes()


def blob_to_vec(blob: bytes | None, dim: int = EMBED_DIM) -> np.ndarray:
    if not blob:
        return np.zeros(dim, dtype=np.float32)
    arr = np.frombuffer(blob, dtype=np.float32)
    if arr.size != dim:
        out = np.zeros(dim, dtype=np.float32)
        n = min(dim, arr.size)
        out[:n] = arr[:n]
        return out
    return arr.copy()


def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def batch_cosine(query_vec: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    if matrix.size == 0:
        return np.zeros(0, dtype=np.float32)
    qn = float(np.linalg.norm(query_vec))
    if qn < 1e-9:
        return np.zeros(matrix.shape[0], dtype=np.float32)
    q = query_vec / qn
    norms = np.linalg.norm(matrix, axis=1)
    safe_norms = np.where(norms > 1e-9, norms, 1.0)
    sims = (matrix @ q) / safe_norms
    return np.where(norms > 1e-9, sims, 0.0).astype(np.float32)
