
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from backend.embedding_cache import EmbeddingCache


class EmbeddingClient:
    MODEL_IDENTIFIER = "BAAI/bge-small-en-v1.5:onnx-cls-v1"

    def __init__(self, model_name="BAAI/bge-small-en-v1.5"):
        self.model_name = self.MODEL_IDENTIFIER

        root = Path(__file__).resolve().parents[1]
        self.model_path = (
            root / "models" / "bge-small-en-v1.5" / "onnx" / "model.onnx"
        )

        cache_dir = (
            Path.home()
            / ".cache"
            / "huggingface"
            / "hub"
            / "models--BAAI--bge-small-en-v1.5"
            / "snapshots"
        )

        tokenizer_files = list(cache_dir.glob("*/tokenizer.json"))

        if not self.model_path.is_file():
            raise FileNotFoundError(f"ONNX model not found: {self.model_path}")

        if not tokenizer_files:
            raise FileNotFoundError("Cached BGE tokenizer not found.")

        self.tokenizer = Tokenizer.from_file(str(tokenizer_files[0]))
        self.tokenizer.enable_truncation(max_length=512)

        self.session = ort.InferenceSession(
            str(self.model_path),
            providers=["CPUExecutionProvider"],
        )

        self.cache = EmbeddingCache()

    def embed(self, texts):
        if not texts:
            return []

        results = [None] * len(texts)
        missing = []

        for i, text in enumerate(texts):
            cached = self.cache.get(self.model_name, text)

            if cached is not None:
                results[i] = cached
            else:
                missing.append((i, text))

        for index, text in missing:
            encoded = self.tokenizer.encode(text)

            inputs = {
                "input_ids": np.array([encoded.ids], dtype=np.int64),
                "attention_mask": np.array(
                    [encoded.attention_mask], dtype=np.int64
                ),
                "token_type_ids": np.array(
                    [encoded.type_ids], dtype=np.int64
                ),
            }

            token_embeddings = self.session.run(
                ["last_hidden_state"], inputs
            )[0]

            # BGE sentence-transformers configuration specifies CLS-token pooling.
            embedding = token_embeddings[:, 0, :]

            embedding = embedding / np.maximum(
                np.linalg.norm(embedding, axis=1, keepdims=True),
                1e-12,
            )

            vector = embedding[0].tolist()
            results[index] = vector
            self.cache.set(self.model_name, text, vector)

        return results
