# Day 10 — keyword retrieval

## Implementation

Added opt-in `/search` `mode=keyword` using `websearch_to_tsquery('simple', ...)`, `ts_rank`, and the same per-source cap. Keyword mode does not embed the query. `debug=true` reports that it uses the `simple` text-search config. The default remains vector and hybrid remains available.

PostgreSQL checks showed English normalization changes `raise_for_status` into `rais` and `status`, and stems `ECONNABORTED` to `econnabort`. The additive migration `database/migrations/20261023_001_add_simple_fts.sql` adds a generated simple-config vector and GIN index without changing or dropping the English `fts` column/index. After migration, all 641 rows had non-null `fts_simple`; the new GIN index was present; `ECONNABORTED` normalized to the intact simple-config lexeme.

## Frozen 45-question evaluation

Both result sets used source cap 2 and k=10. The vector figures reproduce the Day 8 result; keyword figures are from the Day 10 experiment snapshot `3cac3ee4483737c0dc09e89ca682eaeba8f6d085`.

| Mode | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | Mean latency |
|---|---:|---:|---:|---:|---:|---:|
| Vector (Day 8 frozen baseline) | 0.6061 | 0.7879 | 0.7879 | 0.8788 | 0.6950 | 1,742 ms |
| Keyword (simple FTS) | 0.2727 | 0.5152 | 0.6061 | 0.7576 | 0.4226 | 10,360 ms* |

*Keyword p50 latency was 1,704 ms; one transient retrieval retry for q017 took about 386 seconds and inflated the mean. Keyword mode found expected sources for vector misses q010 (rank 9), q014 (rank 2), and q018 (rank 10). q014 is the clearest error-mapping win. Exact identifier/error-string question IDs and ranks are listed in `evaluation/keyword_questions.md`. These measurements use imperfect source-path labels and do not establish answer quality.

## Validation and limitations

- `python -m pytest -q tests/test_search.py tests/test_keyword_retrieval.py`: 7 passed after zero-cap support was added (initial Day 10 run: 6 passed).
- Full `pytest -q` was attempted at baseline and failed collection because pytest imports network-probing `scripts/test_*.py`; chunking tests also attempted to download an uncached tokenizer while DNS was unavailable.
- The production Supabase schema has been additively migrated and verified, but the workspace `.git` directory is read-only, so this project change cannot be committed or tagged here. The evaluation used a clean isolated snapshot commit; its hash is in the result JSON.
- No source filters or `debug` behavior existed in the inspected `/search` implementation. An opt-in debug field was added; no filter contract was invented.
