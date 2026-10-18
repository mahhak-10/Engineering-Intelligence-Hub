# Vector Retrieval Evaluation - v0.0.4

- Retrieval mode: `vector`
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
| hit_at_1 | 0.6061 |
| hit_at_3 | 0.7879 |
| hit_at_5 | 0.7879 |
| hit_at_10 | 0.8788 |
| mrr | 0.695 |
| source_recall_at_5 | 0.7146 |
| source_recall_at_10 | 0.7551 |
| multi_source_question_count | 11 |
| all_expected_sources_at_5 | 0.0909 |
| all_expected_sources_at_10 | 0.0909 |

## Latency (milliseconds)

| Metric | Value |
|---|---:|
| p50 | 1660.177 |
| p95 | 2995.097 |
| Mean | 1830.487 |

## Unanswerable top-1 similarity

- Mean: 0.7226
- Median: 0.7346
- p95: 0.781

These similarity scores are not calibrated probabilities and do not by themselves demonstrate refusal behavior. The retriever returned candidates for every unanswerable question; it has no abstention threshold. The retriever returned candidates for every unanswerable question; it has no abstention threshold.

## Breakdown by question type

| Type | Count | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Source recall@5 | Source recall@10 | All sources@5 | All sources@10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| issue_incident | 14 | 0.9286 | 1.0 | 1.0 | 1.0 | 0.9524 | 0.9524 | 0.9524 | 0.0 | 0.0 |
| multi_source | 10 | 0.3 | 0.4 | 0.4 | 0.7 | 0.3935 | 0.225 | 0.3583 | 0.1 | 0.1 |
| single_source | 9 | 0.4444 | 0.8889 | 0.8889 | 0.8889 | 0.6296 | 0.8889 | 0.8889 | None | None |

## Breakdown by expected repository

| Repository | Count | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Source recall@5 | Source recall@10 | All sources@5 | All sources@10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| axios | 17 | 0.4706 | 0.5882 | 0.5882 | 0.7647 | 0.5452 | 0.4461 | 0.5245 | 0.0 | 0.0 |
| requests | 19 | 0.5789 | 0.7895 | 0.7895 | 0.8421 | 0.6732 | 0.6974 | 0.7325 | 0.125 | 0.125 |
| unknown | 5 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.85 | 0.85 | 0.0 | 0.0 |

## Breakdown by expected source type

| Source type | Count | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Source recall@5 | Source recall@10 | All sources@5 | All sources@10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| code | 15 | 0.4667 | 0.6667 | 0.6667 | 0.8667 | 0.5845 | 0.5056 | 0.5944 | 0.1 | 0.1 |
| doc | 10 | 0.3 | 0.6 | 0.6 | 0.7 | 0.4458 | 0.5 | 0.5667 | 0.1667 | 0.1667 |
| incident | 5 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.85 | 0.85 | 0.0 | 0.0 |
| issue | 10 | 0.9 | 1.0 | 1.0 | 1.0 | 0.9333 | 0.9333 | 0.9333 | 0.0 | 0.0 |

## Ten weakest expected-source outcomes

Reviewed diagnoses, including source-path mismatches, are in [worst10_review.md](worst10_review.md). These are not ten confirmed chunk relevance failures.

## Database integrity at evaluation

- Rows: 641; unique IDs: 641; IDs match `data/chunks.jsonl`.
- Embeddings: 384 dimensions on every row; no null embeddings.
- FTS: no null `fts` values.
- Indexes present: HNSW cosine, GIN FTS, and unique primary-key btree.
