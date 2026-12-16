"""Local Neural Multilingual Embeddings & Cross-Encoder Reranker via ONNX Runtime (0 MB GPU VRAM).

Components:
  1. `OnnxNeuralEmbedder`: runs `multilingual-e5-small` INT8 ONNX (384-dim, 100 languages IT+EN)
     using Rust HuggingFace `tokenizers` + CPU ONNX Runtime with E5 asymmetric query/passage
     prefixes and an in-memory LRU cache.
  2. `OnnxCrossEncoderReranker`: runs `jina-reranker-v2-base-multilingual` INT8 ONNX on top-K
     candidates in a single batched forward pass, returning calibrated sigmoid relevance scores.
  3. Graceful automatic fallback to zero-download `HybridLocalEmbedder` if ONNX weights are
     absent on a host machine.
"""

from __future__ import annotations

import math
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

from .embeddings import EMBED_DIM, HybridLocalEmbedder, LocalEmbedder

_DEFAULT_EMBED_DIRS: tuple[Path, ...] = (
    Path(r"D:\Models\embeddings\multilingual-e5-small"),
    Path(__file__).resolve().parent.parent / ".models" / "embeddings" / "multilingual-e5-small",
)
_DEFAULT_RERANK_DIRS: tuple[Path, ...] = (
    Path(r"D:\Models\embeddings\jina-reranker-v2-multilingual"),
    Path(__file__).resolve().parent.parent / ".models" / "embeddings" / "jina-reranker-v2-multilingual",
)


def _locate_onnx_pair(env_var: str, defaults: Sequence[Path]) -> tuple[Path, Path] | None:
    candidates: list[Path] = []
    env_dir = os.environ.get(env_var)
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend(defaults)
    for root in candidates:
        tok = root / "tokenizer.json"
        if not tok.is_file():
            continue
        for rel in ("onnx/model_int8.onnx", "onnx/model_quantized.onnx", "onnx/model.onnx", "model_int8.onnx", "model.onnx"):
            model_file = root / rel
            if model_file.is_file():
                return model_file, tok
    return None


class LocalReranker(Protocol):
    is_neural: bool
    model_name: str

    def score_pairs(self, query: str, documents: Sequence[str]) -> list[float]: ...


class OnnxNeuralEmbedder:
    """384-dim multilingual neural embedder (`multilingual-e5-small` INT8 ONNX) with LRU cache."""

    def __init__(
        self,
        model_path: Path,
        tokenizer_path: Path,
        *,
        max_length: int = 256,
        num_threads: int | None = None,
        cache_size: int = 4096,
    ) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.dim = EMBED_DIM
        self.is_neural = True
        self.model_name = model_path.parent.parent.name if model_path.parent.name == "onnx" else model_path.parent.name
        self.max_length = max_length
        self._lock = threading.RLock()

        threads = num_threads if num_threads is not None else min(8, max(4, (os.cpu_count() or 8) // 2))
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])
        self._input_names = {i.name for i in self._session.get_inputs()}

        self._tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self._tokenizer.enable_truncation(max_length=max_length)
        self._tokenizer.enable_padding(pad_id=1, pad_token="<pad>")

        self._cache_size = max(128, cache_size)
        self._cache: OrderedDict[str, np.ndarray] = OrderedDict()

    def observe_document(self, text: str) -> None:
        # Neural transformer embeddings do not need corpus IDF tables.
        return None

    def _run_batch(self, prefixed_texts: Sequence[str]) -> np.ndarray:
        if not prefixed_texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        with self._lock:
            encodings = self._tokenizer.encode_batch(list(prefixed_texts))
            input_ids = np.asarray([e.ids for e in encodings], dtype=np.int64)
            attention_mask = np.asarray([e.attention_mask for e in encodings], dtype=np.int64)
            feeds: dict[str, np.ndarray] = {
                "input_ids": input_ids,
                "attention_mask": attention_mask,
            }
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)
            outputs = self._session.run(None, feeds)

        hidden = outputs[0].astype(np.float32)  # [B, L, D]
        mask = attention_mask[:, :, None].astype(np.float32)
        summed = (hidden * mask).sum(axis=1)
        counts = np.clip(mask.sum(axis=1), 1e-9, None)
        pooled = summed / counts
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        pooled = pooled / np.clip(norms, 1e-9, None)
        if pooled.shape[1] != self.dim:
            out = np.zeros((pooled.shape[0], self.dim), dtype=np.float32)
            n = min(self.dim, pooled.shape[1])
            out[:, :n] = pooled[:, :n]
            return out
        return pooled.astype(np.float32)

    def _embed_prefixed(self, prefix: str, text: str) -> np.ndarray:
        clean = text.strip()
        if not clean:
            return np.zeros(self.dim, dtype=np.float32)
        # Keep key compact & bounded for long texts
        key = f"{prefix}{clean[:1200]}"
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached.copy()
        vec = self._run_batch([key])[0]
        with self._lock:
            self._cache[key] = vec
            if len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return vec.copy()

    def embed(self, text: str) -> np.ndarray:
        return self._embed_prefixed("passage: ", text)

    def embed_passage(self, text: str) -> np.ndarray:
        return self._embed_prefixed("passage: ", text)

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed_prefixed("query: ", text)

    def embed_batch(self, texts: Sequence[str], *, is_query: bool = False) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        prefix = "query: " if is_query else "passage: "
        results: list[np.ndarray | None] = [None] * len(texts)
        missing_idx: list[int] = []
        missing_keys: list[str] = []

        with self._lock:
            for i, raw in enumerate(texts):
                clean = raw.strip()
                if not clean:
                    results[i] = np.zeros(self.dim, dtype=np.float32)
                    continue
                k = f"{prefix}{clean[:1200]}"
                cached = self._cache.get(k)
                if cached is not None:
                    self._cache.move_to_end(k)
                    results[i] = cached.copy()
                else:
                    missing_idx.append(i)
                    missing_keys.append(k)

        if missing_keys:
            vecs = self._run_batch(missing_keys)
            with self._lock:
                for idx, k, v in zip(missing_idx, missing_keys, vecs):
                    self._cache[k] = v
                    if len(self._cache) > self._cache_size:
                        self._cache.popitem(last=False)
                    results[idx] = v.copy()

        return np.vstack([r for r in results if r is not None])


class OnnxCrossEncoderReranker:
    """Multilingual Cross-Encoder Reranker (`jina-reranker-v2-base-multilingual` INT8 ONNX)."""

    def __init__(
        self,
        model_path: Path,
        tokenizer_path: Path,
        *,
        max_length: int = 160,
        num_threads: int | None = None,
        cache_size: int = 2048,
    ) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.is_neural = True
        self.model_name = model_path.parent.parent.name if model_path.parent.name == "onnx" else model_path.parent.name
        self.max_length = max_length
        self._lock = threading.RLock()
        self._cache_size = max(128, cache_size)
        self._score_cache: OrderedDict[tuple[str, str], float] = OrderedDict()

        threads = num_threads if num_threads is not None else min(12, max(4, (os.cpu_count() or 8) // 2))
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])
        self._input_names = {i.name for i in self._session.get_inputs()}

        self._tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self._tokenizer.enable_truncation(max_length=max_length)
        self._tokenizer.enable_padding(pad_id=1, pad_token="<pad>")

    def score_pairs(self, query: str, documents: Sequence[str]) -> list[float]:
        """Return calibrated sigmoid relevance probabilities in [0.0, 1.0] for each document."""
        if not documents:
            return []
        q_clean = query.strip()[:420]
        results: list[float | None] = [None] * len(documents)
        missing_idx: list[int] = []
        missing_pairs: list[tuple[str, str]] = []

        with self._lock:
            for i, doc in enumerate(documents):
                d_clean = doc.strip()[:640]
                key = (q_clean, d_clean)
                cached = self._score_cache.get(key)
                if cached is not None:
                    self._score_cache.move_to_end(key)
                    results[i] = cached
                else:
                    missing_idx.append(i)
                    missing_pairs.append(key)

        if missing_pairs:
            with self._lock:
                encodings = self._tokenizer.encode_batch(missing_pairs)
                input_ids = np.asarray([e.ids for e in encodings], dtype=np.int64)
                attention_mask = np.asarray([e.attention_mask for e in encodings], dtype=np.int64)
                feeds: dict[str, np.ndarray] = {
                    "input_ids": input_ids,
                    "attention_mask": attention_mask,
                }
                if "token_type_ids" in self._input_names:
                    feeds["token_type_ids"] = np.asarray([e.type_ids for e in encodings], dtype=np.int64)
                logits = self._session.run(None, feeds)[0]

                flat = np.asarray(logits, dtype=np.float32).reshape(-1)
                for idx, pair_key, x in zip(missing_idx, missing_pairs, flat):
                    prob = 1.0 / (1.0 + math.exp(-float(max(-20.0, min(20.0, x)))))
                    self._score_cache[pair_key] = prob
                    if len(self._score_cache) > self._cache_size:
                        self._score_cache.popitem(last=False)
                    results[idx] = prob

        return [float(r if r is not None else 0.0) for r in results]


# ---------------------------------------------------------------------------
# Process-wide singletons (loaded once, shared across all sessions & projects)
# ---------------------------------------------------------------------------
_SINGLETON_LOCK = threading.Lock()
_NEURAL_EMBEDDER: OnnxNeuralEmbedder | None = None
_NEURAL_EMBEDDER_CHECKED = False
_NEURAL_RERANKER: OnnxCrossEncoderReranker | None = None
_NEURAL_RERANKER_CHECKED = False


def get_default_embedder(*, prefer_neural: bool = True) -> LocalEmbedder:
    """Return process-wide OnnxNeuralEmbedder if installed locally, else HybridLocalEmbedder."""
    global _NEURAL_EMBEDDER, _NEURAL_EMBEDDER_CHECKED
    if not prefer_neural or os.environ.get("PRISM_DISABLE_NEURAL_EMBEDDINGS") == "1":
        return HybridLocalEmbedder()
    with _SINGLETON_LOCK:
        if not _NEURAL_EMBEDDER_CHECKED:
            _NEURAL_EMBEDDER_CHECKED = True
            pair = _locate_onnx_pair("PRISM_EMBEDDING_MODEL_DIR", _DEFAULT_EMBED_DIRS)
            if pair is not None:
                try:
                    _NEURAL_EMBEDDER = OnnxNeuralEmbedder(pair[0], pair[1])
                except Exception:
                    _NEURAL_EMBEDDER = None
        return _NEURAL_EMBEDDER if _NEURAL_EMBEDDER is not None else HybridLocalEmbedder()


def get_default_reranker(*, enabled: bool = True) -> OnnxCrossEncoderReranker | None:
    """Return process-wide multilingual Cross-Encoder Reranker if installed locally."""
    global _NEURAL_RERANKER, _NEURAL_RERANKER_CHECKED
    if not enabled or os.environ.get("PRISM_DISABLE_RERANKER") == "1":
        return None
    with _SINGLETON_LOCK:
        if not _NEURAL_RERANKER_CHECKED:
            _NEURAL_RERANKER_CHECKED = True
            pair = _locate_onnx_pair("PRISM_RERANKER_MODEL_DIR", _DEFAULT_RERANK_DIRS)
            if pair is not None:
                try:
                    _NEURAL_RERANKER = OnnxCrossEncoderReranker(pair[0], pair[1])
                except Exception:
                    _NEURAL_RERANKER = None
        return _NEURAL_RERANKER
