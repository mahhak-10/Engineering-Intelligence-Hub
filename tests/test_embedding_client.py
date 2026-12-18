import hashlib
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from backend import embedding_client as embeddings
from evaluation import provision_staging_corpus as provision
from evaluation.benchmark_corpus import CorpusValidationError, embedding_recipe_sha256
from evaluation.provision_staging_corpus import build_preview


@pytest.fixture
def assets(tmp_path):
    model = tmp_path / "explicit.onnx"
    tokenizer = tmp_path / "explicit.json"
    model.write_bytes(b"fixture model")
    tokenizer.write_bytes(b"fixture tokenizer")
    return embeddings.PinnedEmbeddingAssets(
        model, tokenizer,
        hashlib.sha256(model.read_bytes()).hexdigest(),
        hashlib.sha256(tokenizer.read_bytes()).hexdigest(),
        "fixture export", "fixture tokenizer revision",
    )


@pytest.fixture
def runtime(monkeypatch):
    calls = []

    class Tokenizer:
        @staticmethod
        def from_str(text):
            calls.append(("tokenizer contents", text))
            return Tokenizer()

        @staticmethod
        def from_file(path):
            calls.append(("tokenizer path", path))
            return Tokenizer()

        def enable_truncation(self, **options):
            calls.append(("truncation", options))

        def encode(self, text):
            calls.append(("text", text))
            return SimpleNamespace(ids=[101, 102], attention_mask=[1, 1], type_ids=[0, 0])

    class Session:
        def __init__(self, source, *, providers):
            calls.append(("model", source, providers))
            self.providers = providers
            self.tensor = np.ones((1, 2, 384), dtype=np.float32)
            self.tensor[:, 1, :] = 0

        def disable_fallback(self):
            calls.append(("disable fallback",))

        def get_providers(self):
            return self.providers

        def get_inputs(self):
            return [
                SimpleNamespace(name=name, type="tensor(int64)", shape=["batch", "sequence"])
                for name in ("input_ids", "attention_mask", "token_type_ids")
            ]

        def get_outputs(self):
            return [SimpleNamespace(
                name="last_hidden_state", type="tensor(float)", shape=["batch", "sequence", 384]
            )]

        def run(self, outputs, inputs):
            calls.append(("run", outputs, {k: v.shape for k, v in inputs.items()}))
            return [self.tensor]

    def forbid_cache():
        pytest.fail("Pinned mode opened the application cache")

    monkeypatch.setattr(embeddings.ort, "get_available_providers", lambda: ["CPUExecutionProvider"])
    monkeypatch.setattr(embeddings.ort, "InferenceSession", Session)
    monkeypatch.setattr(embeddings, "Tokenizer", Tokenizer)
    monkeypatch.setattr(embeddings, "EmbeddingCache", forbid_cache)
    return calls


def test_pinned_assets_use_verified_bytes_cpu_and_existing_pooling(assets, runtime):
    client = embeddings.EmbeddingClient(pinned_assets=assets)
    text = "  keep the exact document or query text  "
    first, second = client.embed([text, text])
    assert len(first) == 384 and first == second
    assert np.linalg.norm(first) == pytest.approx(1, abs=1e-6)
    assert runtime[:4] == [
        ("tokenizer contents", "fixture tokenizer"),
        ("truncation", {"max_length": 512, "direction": "right"}),
        ("model", b"fixture model", ["CPUExecutionProvider"]),
        ("disable fallback",),
    ]
    assert [call for call in runtime if call[0] == "text"] == [("text", text)] * 2
    assert client.cache is None
    assert client.embedding_recipe_sha256 == embedding_recipe_sha256(client.embedding_recipe)


@pytest.mark.parametrize("asset", ["model", "tokenizer"])
@pytest.mark.parametrize("problem", ["missing", "SHA-256 mismatch"])
def test_bad_assets_fail_before_loading_either_asset(assets, runtime, asset, problem):
    path = getattr(assets, f"{asset}_path")
    if problem == "missing":
        path.unlink()
    else:
        path.write_bytes(b"changed fixture bytes")
    with pytest.raises(embeddings.EmbeddingValidationError, match=f"{asset} asset.*{problem}"):
        embeddings.EmbeddingClient(pinned_assets=assets)
    assert runtime == []


def test_cpu_provider_is_required_without_fallback(assets, runtime, monkeypatch):
    monkeypatch.setattr(embeddings.ort, "get_available_providers", lambda: ["OtherProvider"])
    with pytest.raises(embeddings.EmbeddingValidationError, match="CPU.*unavailable"):
        embeddings.EmbeddingClient(pinned_assets=assets)
    assert runtime == []


def test_pinned_init_error_omits_raw_runtime_details(assets, runtime, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("private asset location")

    monkeypatch.setattr(embeddings.ort, "InferenceSession", fail)
    with pytest.raises(embeddings.EmbeddingValidationError) as error:
        embeddings.EmbeddingClient(pinned_assets=assets)
    assert str(error.value) == "Pinned embedding initialization failed: RuntimeError"
    assert error.value.__suppress_context__


@pytest.mark.parametrize("bad_value", [0.0, np.nan, np.inf, -np.inf])
def test_pinned_inference_rejects_invalid_cls_norm(assets, runtime, bad_value):
    client = embeddings.EmbeddingClient(pinned_assets=assets)
    client.session.tensor[:, 0, :] = bad_value
    with pytest.raises(embeddings.EmbeddingValidationError, match="invalid embedding norm"):
        client.embed(["fixture"])


def test_pinned_inference_rejects_wrong_output_dimension(assets, runtime):
    client = embeddings.EmbeddingClient(pinned_assets=assets)
    client.session.tensor = np.ones((1, 2, 383), dtype=np.float32)
    with pytest.raises(embeddings.EmbeddingValidationError, match="invalid embedding dimensions"):
        client.embed(["fixture"])


def test_pinned_inference_error_omits_text(assets, runtime, monkeypatch):
    client = embeddings.EmbeddingClient(pinned_assets=assets)

    def fail(text):
        raise RuntimeError(text)

    monkeypatch.setattr(client.tokenizer, "encode", fail)
    with pytest.raises(embeddings.EmbeddingValidationError) as error:
        client.embed(["private fixture text"])
    assert str(error.value) == "Pinned embedding inference failed: RuntimeError"
    assert error.value.__suppress_context__


def test_pinned_empty_batch_and_blank_input_do_not_run_inference(assets, runtime):
    client = embeddings.EmbeddingClient(pinned_assets=assets)
    assert client.embed([]) == []
    with pytest.raises(embeddings.EmbeddingValidationError, match="nonblank text"):
        client.embed(["valid fixture", " \t "])
    assert not any(call[0] == "run" for call in runtime)


def test_recipe_digest_changes_and_recipes_never_share_cached_vectors(assets, runtime):
    first = embeddings.EmbeddingClient(pinned_assets=assets)
    same = embeddings.EmbeddingClient(pinned_assets=assets)
    assert first.embedding_recipe_sha256 == same.embedding_recipe_sha256
    second = embeddings.EmbeddingClient(pinned_assets=replace(
        assets, model_provenance="another candidate export"
    ))
    assert second.embedding_recipe_sha256 != first.embedding_recipe_sha256
    second.session.tensor[:, 0, :] = -1
    assert first.embed(["same text"])[0] == pytest.approx(
        [-v for v in second.embed(["same text"])[0]]
    )
    assert first.cache is None and second.cache is None
    assert sum(call[0] == "run" for call in runtime) == 2


def test_default_application_uses_existing_paths_and_shared_cache(tmp_path, runtime, monkeypatch):
    monkeypatch.setattr(embeddings, "__file__", str(tmp_path / "backend/embedding_client.py"))
    monkeypatch.setattr(embeddings.Path, "home", lambda: tmp_path)
    model = tmp_path / "models/bge-small-en-v1.5/onnx/model.onnx"
    tokenizer = tmp_path / (
        ".cache/huggingface/hub/models--BAAI--bge-small-en-v1.5/snapshots/default/tokenizer.json"
    )
    for path in model, tokenizer:
        path.parent.mkdir(parents=True)
        path.touch()
    saved = {(embeddings.EmbeddingClient.MODEL_IDENTIFIER, "cached"): [0.5]}
    cache = SimpleNamespace(
        get=lambda name, text: saved.get((name, text)),
        set=lambda name, text, value: saved.__setitem__((name, text), value),
    )
    monkeypatch.setattr(embeddings, "EmbeddingCache", lambda: cache)
    client = embeddings.EmbeddingClient()
    cached, fresh = client.embed(["cached", ""])
    assert cached == [0.5]
    assert fresh == saved[(client.model_name, "")]
    assert runtime[:3] == [
        ("tokenizer path", str(tokenizer)),
        ("truncation", {"max_length": 512}),
        ("model", str(model), ["CPUExecutionProvider"]),
    ]
    assert sum(call[0] == "run" for call in runtime) == 1


def test_unapproved_corpus_preview_never_initializes_model(runtime, monkeypatch):
    def reject_unapproved(_root):
        raise CorpusValidationError("Frozen artifact is not tracked at HEAD")

    monkeypatch.setattr(provision, "validate_frozen_corpus", reject_unapproved)
    with pytest.raises(CorpusValidationError, match="Frozen artifact is not tracked at HEAD"):
        build_preview()
    assert runtime == []


def test_approved_draft_preview_never_initializes_model(runtime):
    preview = build_preview()
    assert preview["embedding_recipe_status"] == "approved"
    assert preview["database_access"] == "not_requested"
    assert preview["checkout_status"] in {"approved_uncommitted_draft", "committed"}
    assert runtime == []
