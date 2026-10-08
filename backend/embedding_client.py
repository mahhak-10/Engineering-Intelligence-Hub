from sentence_transformers import SentenceTransformer

from backend.embedding_cache import EmbeddingCache


class EmbeddingClient:
    def __init__(self, model_name="BAAI/bge-small-en-v1.5"):
        self.model_name = model_name
        self.model = SentenceTransformer(model_name)
        self.cache = EmbeddingCache()

    def embed(self, texts):
        if not texts:
            return []

        results = []
        missing_texts = []
        missing_indices = []

        for i, text in enumerate(texts):
            cached = self.cache.get(self.model_name, text)

            if cached is not None:
                results.append(cached)
            else:
                results.append(None)
                missing_texts.append(text)
                missing_indices.append(i)

        if missing_texts:
            embeddings = self.model.encode(
                missing_texts,
                normalize_embeddings=True,
                show_progress_bar=False
            )

            for index, text, embedding in zip(
                missing_indices,
                missing_texts,
                embeddings
            ):
                embedding = embedding.tolist()

                results[index] = embedding

                self.cache.set(
                    self.model_name,
                    text,
                    embedding
                )

        return results