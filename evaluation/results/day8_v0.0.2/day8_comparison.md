# Day 8 retrieval evaluation and cap decision

- Git commit: `8837a4aa460522922de8719258f5c69413c40f14` (working tree dirty; not reproducible from commit alone)
- Corpus: 641 chunks; SHA256 `972797c40601b52d8757ab3c3216e262121eb5ff6d8b9a3a5767e72a70b163e0`
- Frozen benchmark: 45 questions (33 answerable, 12 unanswerable); SHA256 `5ea6fe91f1d68c5f4f7b04020d6dbb8ebbbb6807dc70796daca0e2deefb66f3c`
- Retrieval: k=10, local BGE-small ONNX (384 dimensions), source cap=2, candidate multiplier=10, hybrid RRF k=60, query prefix off.
- Full-set metrics use frozen source paths, not chunk relevance; known label mismatches make them non-definitive for answer quality.

## Full 45-question results — source-path labels

| Mode | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Source recall@5 | Mean latency |
|---|---:|---:|---:|---:|---:|---:|---:|
| vector | 0.6061 | 0.7879 | 0.7879 | 0.8788 | 0.6950 | 0.7146 | 1830.5 ms |
| hybrid | 0.4242 | 0.5455 | 0.6667 | 0.8182 | 0.5235 | 0.5960 | 2271.1 ms |

## Hybrid source cap comparison — validated chunk judgments, 18 questions

| Cap | Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 | Relevant chunk recall@10 |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.5000 | 0.7778 | 0.8889 | 0.6312 | 0.3277 | 0.2456 |
| 2 | 0.5000 | 0.9444 | 1.0000 | 0.6894 | 0.4724 | 0.4938 |

Cap 2 leads cap 1 on all listed chunk-level relevance metrics, supporting cap 2 for the next experiment. Do not promote vector or hybrid from the 18-question slice. Full 45-question frozen path labels favor vector, but both remain available pending larger chunk-level judgments.

## Judgment audit

The original frozen v0.2 and cap2-expanded judgment files remain unchanged. Full text was reviewed for issue-derived positives and q001/q008/q018 excerpts. A separate validated qrels copy corrects three labels: q001 issue 5430 (keyword list, no adapter selection) 1→0; q008 issue 1174 (timeout handling, not interceptor removal) 1→0; q018 Axios._request lines 230–260 (interceptor dispatch, no shared defaults) 2→0. q026 grade-2 issue chunks describe the default/request-agent override and circular-reference recursion. The frozen v0.2 and cap2-expanded files are unchanged.

## Unanswerable questions

Both modes returned candidates for all 12 unanswerable questions; no abstention threshold is implemented. Score distributions are reported per mode but are not calibrated refusal probabilities.

## Database integrity

641 rows and unique chunk IDs exactly match the local corpus; all embeddings have 384 dimensions; no embedding or FTS nulls; HNSW cosine, GIN FTS, and unique primary-key indexes are present.

## Ten worst outcomes

See [worst10_review.md](worst10_review.md). This orders the weakest expected-source outcomes; several are label mismatches rather than relevance failures.

## Artifacts

- `hybrid_v0.0.1_cap2.json` and `.md`
- `vector_v0.0.4_cap2.json` and `.md`
- `chunk_revalidation/cap1/hybrid.json` and `chunk_revalidation/cap2/hybrid.json`
- `day8_comparison.json`
- `worst10_review.md`
