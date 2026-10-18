# Hybrid Retrieval Evaluation - v0.0.1

- Retrieval mode: `hybrid`
- Questions: 45
- Answerable: 33
- Unanswerable: 12
- Git commit: `8837a4aa460522922de8719258f5c69413c40f14`
- Working tree clean: `false` (uncommitted candidate snapshot)
- Corpus chunks: `641`; SHA256 `972797c40601b52d8757ab3c3216e262121eb5ff6d8b9a3a5767e72a70b163e0`
- Frozen questions SHA256: `5ea6fe91f1d68c5f4f7b04020d6dbb8ebbbb6807dc70796daca0e2deefb66f3c`
- Source cap: `2`; candidate multiplier: `10`; RRF k: `60`
- Working tree clean: `false` (this is an uncommitted candidate snapshot)
- Corpus chunks: `641` (local corpus SHA256 `972797c40601b52d8757ab3c3216e262121eb5ff6d8b9a3a5767e72a70b163e0`)
- Frozen questions SHA256: `5ea6fe91f1d68c5f4f7b04020d6dbb8ebbbb6807dc70796daca0e2deefb66f3c`
- Source cap: `2`; candidate multiplier: `10`; RRF k: `60`
- Embedding model: `BAAI/bge-small-en-v1.5:onnx-cls-v1`
- Retrieval k: 10
- Max chunks per source: 2
- Query prefix: off

## Answerable metrics

| Metric | Value |
|---|---:|
| hit_at_1 | 0.4242 |
| hit_at_3 | 0.5455 |
| hit_at_5 | 0.6667 |
| hit_at_10 | 0.8182 |
| mrr | 0.5235 |
| source_recall_at_5 | 0.596 |
| source_recall_at_10 | 0.6692 |
| multi_source_question_count | 11 |
| all_expected_sources_at_5 | 0.0909 |
| all_expected_sources_at_10 | 0.0909 |

## Latency (milliseconds)

| Metric | Value |
|---|---:|
| p50 | 2025.284 |
| p95 | 3942.6282 |
| Mean | 2271.13 |

## Unanswerable top-1 similarity

- Mean: 0.7025
- Median: 0.7123
- p95: 0.7579

These similarity scores are not calibrated probabilities and do not by themselves demonstrate refusal behavior. The retriever returned candidates for every unanswerable question; it has no abstention threshold. The retriever returned candidates for every unanswerable question; it has no abstention threshold.

## Breakdown by question type

| Type | Count | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Source recall@5 | Source recall@10 | All sources@5 | All sources@10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| issue_incident | 14 | 0.7143 | 0.9286 | 1.0 | 1.0 | 0.8155 | 0.9524 | 0.9524 | 0.0 | 0.0 |
| multi_source | 10 | 0.2 | 0.2 | 0.4 | 0.8 | 0.3033 | 0.2333 | 0.375 | 0.1 | 0.1 |
| single_source | 9 | 0.2222 | 0.3333 | 0.4444 | 0.5556 | 0.3139 | 0.4444 | 0.5556 | None | None |

## Breakdown by expected repository

| Repository | Count | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Source recall@5 | Source recall@10 | All sources@5 | All sources@10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| axios | 17 | 0.2941 | 0.2941 | 0.4706 | 0.7059 | 0.3696 | 0.3333 | 0.4167 | 0.0 | 0.0 |
| requests | 19 | 0.4211 | 0.5263 | 0.6316 | 0.8947 | 0.5346 | 0.5789 | 0.7061 | 0.125 | 0.125 |
| unknown | 5 | 0.4 | 0.8 | 0.8 | 1.0 | 0.5667 | 0.8 | 0.85 | 0.0 | 0.0 |

## Breakdown by expected source type

| Source type | Count | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Source recall@5 | Source recall@10 | All sources@5 | All sources@10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| code | 15 | 0.2667 | 0.2667 | 0.4667 | 0.6667 | 0.3406 | 0.3111 | 0.3833 | 0.1 | 0.1 |
| doc | 10 | 0.3 | 0.4 | 0.5 | 0.9 | 0.4292 | 0.4 | 0.6167 | 0.1667 | 0.1667 |
| incident | 5 | 0.4 | 0.8 | 0.8 | 1.0 | 0.5667 | 0.8 | 0.85 | 0.0 | 0.0 |
| issue | 10 | 0.8 | 0.9 | 1.0 | 1.0 | 0.875 | 0.9333 | 0.9333 | 0.0 | 0.0 |

## Ten weakest expected-source outcomes

Reviewed diagnoses, including path-label mismatches, are in [worst10_review.md](worst10_review.md). These are not ten confirmed chunk relevance failures.

## Database integrity at evaluation

- Rows: 641; unique IDs: 641; IDs match `data/chunks.jsonl`.
- Embeddings: 384 dimensions on every row; no null embeddings.
- FTS: no null `fts` values.
- Indexes present: HNSW cosine, GIN FTS, and unique primary-key btree.
