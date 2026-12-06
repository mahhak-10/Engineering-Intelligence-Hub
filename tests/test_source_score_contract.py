"""Tests for the proposed additive source-score metadata contract.

The legacy ``score`` field remains available for compatibility. New clients
must use ``score_metadata`` for meaning and must treat absent/invalid values as
unknown, never as model confidence.
"""

import json

import pytest

from backend import main
from backend.chat import StaticLLMClient, public_sources


EXPECTED_SCORE_SEMANTICS = {
    "vector": ("cosine_similarity", "cosine_similarity"),
    "keyword": ("ts_rank", "ts_rank"),
    "keyword_or": ("ts_rank_cd", "ts_rank_cd"),
    "keyword_identifier": ("ts_rank_cd", "ts_rank_cd"),
    "keyword_combined": ("weighted_ts_rank_cd", "weighted_ts_rank_cd"),
    "hybrid": ("cosine_similarity", "reciprocal_rank_fusion"),
}


def source_row(chunk_id="chunk-1", **scores):
    return {
        "chunk_id": chunk_id,
        "source_path": f"docs/{chunk_id}.md",
        "doc_type": "doc",
        "repo": "eih",
        "heading_path": "Reference",
        "start_line": 1,
        "end_line": 2,
        "page_number": None,
        "text": f"Source text for {chunk_id}.",
        **scores,
    }


@pytest.mark.parametrize("mode", EXPECTED_SCORE_SEMANTICS)
def test_source_score_metadata_names_display_and_ranking_metrics(mode):
    row = source_row(
        similarity=0.81,
        keyword_score=0.12,
        hybrid_score=0.031,
    )

    source = public_sources([row], mode)[0]

    display_metric, ranking_metric = EXPECTED_SCORE_SEMANTICS[mode]
    metadata = source["score_metadata"]
    assert source["score"] == 0.81  # Existing consumers retain the old field.
    assert metadata == {
        "retrieval_mode": mode,
        "value": 0.81,
        "metric": display_metric,
        "ranking_metric": ranking_metric,
        "ranking_value": 0.031 if mode == "hybrid" else (0.12 if mode.startswith("keyword") else 0.81),
    }


@pytest.mark.parametrize("invalid", [None, True, False, float("nan"), float("inf"), float("-inf"), "bad-score"])
def test_invalid_score_values_are_unknown_not_zero_or_confidence(invalid):
    source = public_sources([source_row(similarity=invalid, keyword_score=invalid, hybrid_score=invalid)], "hybrid")[0]

    assert source["score_metadata"]["value"] is None
    assert source["score_metadata"]["ranking_value"] is None
    assert source["score_metadata"]["metric"] == "cosine_similarity"
    assert source["score_metadata"]["ranking_metric"] == "reciprocal_rank_fusion"
    # The old compatibility field remains numeric; the new metadata marks it unusable.
    assert source["score"] == 0.0


def test_missing_mode_and_scores_have_unknown_metadata():
    source = public_sources([source_row()], None)[0]

    assert source["score_metadata"] == {
        "retrieval_mode": None,
        "value": None,
        "metric": "unknown",
        "ranking_metric": "unknown",
        "ranking_value": None,
    }


def test_score_metadata_preserves_retrieved_source_order():
    rows = [
        source_row("first", similarity=0.7, hybrid_score=0.04),
        source_row("second", similarity=0.9, hybrid_score=0.02),
    ]

    sources = public_sources(rows, "hybrid")

    assert [item["id"] for item in sources] == ["first", "second"]
    assert [item["score_metadata"]["ranking_value"] for item in sources] == [0.04, 0.02]


@pytest.mark.anyio
async def test_normal_and_streaming_chat_emit_identical_score_metadata(monkeypatch):
    monkeypatch.setenv("EIH_TEST_STUB_LLM", "0")
    monkeypatch.setenv("LLM_BASE_URL", "https://provider.example.test/v1")
    monkeypatch.setenv("LLM_MODEL", "score-contract-test")
    monkeypatch.setenv("CHAT_ABSTENTION_ENABLED", "false")
    rows = [source_row(similarity=0.81, hybrid_score=0.031, vector_rank=2, text_rank=1)]
    monkeypatch.setattr(main, "embedding_client", object())
    monkeypatch.setattr(main, "search_chunks", lambda *args, **kwargs: rows)
    monkeypatch.setattr(main, "get_llm_client", lambda: StaticLLMClient(json.dumps({
        "answer": "Supported claim [1].", "citations": [1], "insufficient_evidence": False,
    })))
    monkeypatch.setattr(main.history_store, "ensure_conversation", lambda *_: "00000000-0000-0000-0000-000000000001")
    monkeypatch.setattr(main.history_store, "get_history", lambda *_: [])
    saved_exchanges = []
    monkeypatch.setattr(main.history_store, "save_exchange", lambda *args, **kwargs: saved_exchanges.append(args))

    request = main.ChatRequest(question="Question?", mode="hybrid")
    normal = main.chat(request)
    stream = await main.chat_stream(request)
    frames = [part.decode() if isinstance(part, bytes) else part async for part in stream.body_iterator]
    final = next(
        json.loads(line.removeprefix("data: "))
        for frame in frames if frame.startswith("event: final")
        for line in frame.splitlines() if line.startswith("data: ")
    )

    assert final["sources"] == normal["sources"]
    assert final["sources"][0]["score_metadata"]["retrieval_mode"] == "hybrid"
    assert final["sources"][0]["score_metadata"]["metric"] == "cosine_similarity"
    assert final["sources"][0]["score_metadata"]["ranking_metric"] == "reciprocal_rank_fusion"
    assert saved_exchanges[0][4] == normal["sources"]
    assert saved_exchanges[1][4] == final["sources"]

