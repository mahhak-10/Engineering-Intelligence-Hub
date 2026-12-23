import hashlib
import os
import platform
import sys
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from backend.embedding_cache import EmbeddingCache


_CPU_PROVIDER = "CPUExecutionProvider"
_MAX_TOKENS = 512
_DIMENSIONS = 384
_OUTPUT = "last_hidden_state"
_INPUTS = {"input_ids", "attention_mask", "token_type_ids"}
_NORM_FLOOR = 1e-12


class EmbeddingValidationError(ValueError):
    """A sanitized pinned-embedding error."""


@dataclass(frozen=True)
class PinnedEmbeddingAssets:
    model_path: Path
    tokenizer_path: Path
    model_sha256: str
    tokenizer_sha256: str
    model_provenance: str
    tokenizer_provenance: str


class EmbeddingClient:
    MODEL_IDENTIFIER = "BAAI/bge-small-en-v1.5:onnx-cls-v1"

    def __init__(
        self, model_name="BAAI/bge-small-en-v1.5", *,
        pinned_assets: PinnedEmbeddingAssets | None = None,
        cache_enabled=True, cpu_threads=None,
    ):
        self.model_name = self.MODEL_IDENTIFIER
        if pinned_assets is not None:
            self._load_pinned(pinned_assets)
            # Benchmark vectors never read or write the application cache.
            self.cache = None
            return

        root = Path(__file__).resolve().parents[1]
        self.model_path = Path(os.environ.get("EIH_MODEL_PATH",
            root / "models" / "bge-small-en-v1.5" / "onnx" / "model.onnx"))

        cache_dir = (
            Path.home()
            / ".cache"
            / "huggingface"
            / "hub"
            / "models--BAAI--bge-small-en-v1.5"
            / "snapshots"
        )
        tokenizer_path = os.environ.get("EIH_TOKENIZER_PATH")
        tokenizer_files = [Path(tokenizer_path)] if tokenizer_path else list(cache_dir.glob("*/tokenizer.json"))

        if not self.model_path.is_file():
            raise FileNotFoundError(f"ONNX model not found: {self.model_path}")

        if not tokenizer_files:
            raise FileNotFoundError("Cached BGE tokenizer not found.")

        self.tokenizer = Tokenizer.from_file(str(tokenizer_files[0]))
        self.tokenizer.enable_truncation(max_length=_MAX_TOKENS)
        options = {}
        if cpu_threads is not None:
            session_options = ort.SessionOptions()
            session_options.intra_op_num_threads = cpu_threads
            session_options.inter_op_num_threads = cpu_threads
            options["sess_options"] = session_options
        self.session = ort.InferenceSession(
            str(self.model_path),
            providers=[_CPU_PROVIDER],
            **options,
        )
        self.cache = EmbeddingCache() if cache_enabled else None

    def _load_pinned(self, assets: PinnedEmbeddingAssets):
        from evaluation.benchmark_corpus import (
            CorpusValidationError,
            embedding_recipe_sha256,
        )

        recipe = {
            "model_sha256": assets.model_sha256,
            "tokenizer_sha256": assets.tokenizer_sha256,
            "model_provenance": assets.model_provenance,
            "tokenizer_provenance": assets.tokenizer_provenance,
            "tokenization": "Pinned tokenizer JSON with special tokens enabled",
            "truncation": f"Right truncation to {_MAX_TOKENS} tokens including special tokens",
            "pooling": f"CLS token from {_OUTPUT}",
            "normalization": f"L2 normalization; require finite raw norm >= {_NORM_FLOOR}",
            "document_input": "Exact nonblank chunk text without an added prefix",
            "query_input": "Exact nonblank question text without an added prefix",
            "dimensions": _DIMENSIONS,
            "runtime_provider": _CPU_PROVIDER,
            "dependency_versions": {
                "python": platform.python_version(),
                "numpy": version("numpy"),
                "onnxruntime": version("onnxruntime"),
                "tokenizers": version("tokenizers"),
                "platform": f"{sys.platform}/{platform.machine().lower()}",
            },
        }
        try:
            recipe_sha256 = embedding_recipe_sha256(recipe)
        except CorpusValidationError:
            raise EmbeddingValidationError("Invalid pinned embedding recipe") from None

        model = _verified_asset(assets.model_path, assets.model_sha256, "model")
        tokenizer = _verified_asset(assets.tokenizer_path, assets.tokenizer_sha256, "tokenizer")
        try:
            if _CPU_PROVIDER not in ort.get_available_providers():
                raise EmbeddingValidationError("CPU execution provider is unavailable")
            self.tokenizer = Tokenizer.from_str(tokenizer.decode("utf-8"))
            self.tokenizer.enable_truncation(max_length=_MAX_TOKENS, direction="right")
            # Load the verified bytes so the runtime cannot reopen a changed path.
            self.session = ort.InferenceSession(model, providers=[_CPU_PROVIDER])
            self.session.disable_fallback()
            inputs = self.session.get_inputs()
            output = next(
                (item for item in self.session.get_outputs() if item.name == _OUTPUT), None
            )
            if (
                self.session.get_providers() != [_CPU_PROVIDER]
                or len(inputs) != len(_INPUTS)
                or {item.name for item in inputs} != _INPUTS
                or any(item.type != "tensor(int64)" or len(item.shape) != 2 for item in inputs)
                or output is None
                or output.type != "tensor(float)"
                or len(output.shape) != 3
                or output.shape[-1] != _DIMENSIONS
            ):
                raise EmbeddingValidationError("Pinned model does not match the embedding contract")
        except EmbeddingValidationError:
            raise
        except Exception as exc:
            raise EmbeddingValidationError(
                f"Pinned embedding initialization failed: {type(exc).__name__}"
            ) from None
        self.model_path = assets.model_path
        self.embedding_recipe = recipe
        self.embedding_recipe_sha256 = recipe_sha256

    def embed(self, texts):
        if not texts:
            return []
        if self.cache is None:
            if any(not isinstance(text, str) or not text.strip() for text in texts):
                raise EmbeddingValidationError("Pinned embedding input must be nonblank text")
            try:
                return [self._embed_one(text, pinned=True) for text in texts]
            except EmbeddingValidationError:
                raise
            except Exception as exc:
                raise EmbeddingValidationError(
                    f"Pinned embedding inference failed: {type(exc).__name__}"
                ) from None

        results = [None] * len(texts)
        missing = []
        for i, text in enumerate(texts):
            cached = self.cache.get(self.model_name, text)
            if cached is not None:
                results[i] = cached
            else:
                missing.append((i, text))

        for index, text in missing:
            vector = self._embed_one(text)
            results[index] = vector
            self.cache.set(self.model_name, text, vector)
        return results

    def _embed_one(self, text, *, pinned=False):
        encoded = self.tokenizer.encode(text)
        inputs = {
            "input_ids": np.array([encoded.ids], dtype=np.int64),
            "attention_mask": np.array([encoded.attention_mask], dtype=np.int64),
            "token_type_ids": np.array([encoded.type_ids], dtype=np.int64),
        }
        size = len(encoded.ids)
        if pinned and (
            not 1 <= size <= _MAX_TOKENS
            or any(value.shape != (1, size) for value in inputs.values())
        ):
            raise EmbeddingValidationError("Pinned tokenizer returned invalid input shapes")
        token_embeddings = self.session.run([_OUTPUT], inputs)[0]
        if pinned and (
            token_embeddings.shape != (1, size, _DIMENSIONS)
            or token_embeddings.dtype != np.float32
        ):
            raise EmbeddingValidationError("Pinned model returned invalid embedding dimensions or type")

        # BGE sentence-transformers configuration specifies CLS-token pooling.
        embedding = token_embeddings[:, 0, :]
        norm = np.linalg.norm(embedding, axis=1, keepdims=True)
        if pinned and (not np.isfinite(norm).all() or norm.item() < _NORM_FLOOR):
            raise EmbeddingValidationError("Pinned model returned an invalid embedding norm")
        embedding = embedding / np.maximum(norm, _NORM_FLOOR)
        return embedding[0].tolist()


def _verified_asset(path: Path, expected_sha256: str, kind: str) -> bytes:
    try:
        if not path.is_file():
            raise EmbeddingValidationError(f"Pinned {kind} asset is missing")
        data = path.read_bytes()
    except OSError:
        raise EmbeddingValidationError(f"Pinned {kind} asset is unreadable") from None
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise EmbeddingValidationError(f"Pinned {kind} asset SHA-256 mismatch")
    return data
