# Isolated retrieval benchmark release

The benchmark completed **28 runs and 1,260 question evaluations** across three baselines, seven probes, and 18 ablations. Every run evaluated the same 45 questions. Metrics use the same 33 answerable questions, including 11 that require multiple sources. The release also preserves 12 unanswerable questions for answer and abstention review.

## Recommendation and original targets

| Decision | Measured result |
| --- | --- |
| Default for maximum source coverage | Original 641-chunk corpus, vector, k=10, cap 2. 87.88% hit rate, 0.6697 MRR, 77.27% source recall. |
| Best measured five-result configuration | Vector, 500-token chunks, 50-token overlap, headers on, cap 1. 87.88% Hit@5, 0.6717 MRR, 76.01% source recall. |
| Highest MRR | Vector, 500-token chunks, zero overlap, headers on, k=5, cap 2. 0.6904 MRR, 81.82% Hit@5, 72.47% source recall. The combination of zero overlap and cap 1 remains untested. |

The original **80% Hit@5** target was met by the best measured five-result configuration, with 29 hits out of 33. The original vector baseline scored 75.76% at k=5. The best observed complete multi-source coverage was 1 of 11 questions in any run.

The answer targets of **75% correctness**, **90% citation support**, **80% abstention recall**, and **p50 under four seconds** remain unmeasured. The latency target covers retrieval, answer generation, and judging. The table below gives retrieval timings only. [Original target definitions](../run_answer_eval.py#L186)

## All 28 runs

Hit rate counts questions with at least one expected source in the returned results. MRR averages reciprocal first-relevant rank with zero for misses. Source recall averages each question's fraction of expected sources returned. Complete counts multi-source questions with every expected source present, out of 11. Latency is the median over all 45 questions.

| Set | Run | k | Hit rate | MRR | Source recall | Complete | p50 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline | vector | 10 | 87.88% | 0.6697 | 77.27% | 1 | 1108.1 |
| Baseline | keyword | 10 | 69.70% | 0.4283 | 57.58% | 1 | 506.5 |
| Baseline | hybrid | 10 | 69.70% | 0.4430 | 57.07% | 1 | 1239.2 |
| Probe | baseline_topk_3 | 3 | 75.76% | 0.6515 | 69.70% | 1 | 1015.3 |
| Probe | baseline_topk_5 | 5 | 75.76% | 0.6515 | 70.71% | 1 | 1136.6 |
| Probe | baseline_topk_8 | 8 | 87.88% | 0.6697 | 74.49% | 1 | 1617.7 |
| Probe | baseline_sourcecap_none | 5 | 75.76% | 0.6515 | 69.70% | 1 | 1401.0 |
| Probe | baseline_sourcecap_1 | 5 | 84.85% | 0.6763 | 73.48% | 1 | 1574.4 |
| Probe | baseline_keyword_topk_5 | 5 | 60.61% | 0.4152 | 52.02% | 1 | 865.1 |
| Probe | baseline_hybrid_topk_5 | 5 | 57.58% | 0.4258 | 52.53% | 1 | 1584.6 |
| Ablation | chunk_size_300 | 5 | 75.76% | 0.6894 | 69.70% | 1 | 1018.4 |
| Ablation | chunk_size_500 | 5 | 78.79% | 0.6364 | 67.42% | 0 | 600.6 |
| Ablation | chunk_size_800 | 5 | 75.76% | 0.6753 | 66.41% | 1 | 552.5 |
| Ablation | overlap_0 | 5 | 81.82% | 0.6904 | 72.47% | 1 | 534.3 |
| Ablation | overlap_50 | 5 | 78.79% | 0.6364 | 67.42% | 0 | 601.2 |
| Ablation | overlap_100 | 5 | 75.76% | 0.6187 | 68.18% | 0 | 648.5 |
| Ablation | header_on | 5 | 78.79% | 0.6364 | 67.42% | 0 | 598.0 |
| Ablation | header_off | 5 | 63.64% | 0.5056 | 58.08% | 0 | 573.5 |
| Ablation | topk_3 | 3 | 66.67% | 0.6061 | 62.63% | 0 | 591.2 |
| Ablation | topk_5 | 5 | 78.79% | 0.6364 | 67.42% | 0 | 598.6 |
| Ablation | topk_8 | 8 | 87.88% | 0.6515 | 77.02% | 1 | 580.2 |
| Ablation | sourcecap_none | 5 | 78.79% | 0.6333 | 67.42% | 0 | 600.5 |
| Ablation | sourcecap_1 | 5 | 87.88% | 0.6717 | 76.01% | 1 | 673.5 |
| Ablation | sourcecap_2 | 5 | 78.79% | 0.6364 | 67.42% | 0 | 1527.3 |
| Ablation | vector_500_no_header | 5 | 63.64% | 0.5056 | 58.08% | 0 | 223.2* |
| Ablation | keyword_only | 5 | 81.82% | 0.5424 | 65.15% | 0 | 24.1* |
| Ablation | hybrid | 5 | 57.58% | 0.4101 | 53.03% | 0 | 16.4* |
| Ablation | hybrid_header | 5 | 66.67% | 0.4384 | 62.12% | 0 | 17.9* |

\* Query-only timing after snapshot reuse. Other rows include per-question verification. The uncapped probe includes the 321.038-second timeout and retry. These single-run timings support descriptive comparisons within the same timing scope. Repeated configurations are controls, and the 1,260 evaluations reuse the same question set. Ranking estimates are specific to this corpus and question set.

## Method and evidence

- The baseline freezes 44 documents, 641 chunks, 28 required sources, and 45 questions. The corpus includes explicitly synthetic incident reports. [Corpus provenance](../INCIDENT_CORPUS_PROVENANCE.md)
- PostgreSQL 16 with pgvector 0.8.2 runs on loopback. Baseline and variants have separate instances and persistent volumes. The approved embedding recipe uses pinned BAAI/bge-small-en-v1.5 ONNX and tokenizer bytes, 384 dimensions, CLS pooling, and normalized vectors. [Recipe and asset pins](../approved_benchmark_recipe.json)
- Each plan binds the checkout, corpus, recipe, destination, and instance. Publication verifies exact membership, active and backup embeddings, and privileges. Evaluation uses an attested read-only repeatable-read transaction per variant for resumed runs. [Baseline evidence](isolated_baseline_2fc9e29.json) · [Probe evidence](isolated_readonly_probes_2fc9e29.json) · [Ablation evidence](isolated_variants_c1c7d18.json)

## Reproduce the audit from existing files

Use the approved Windows Python 3.10 environment, the retained report directory, and a clean checkout at `c1c7d1801550dd50cf503a0b05755926336209df`. Run from the primary checkout. The verifier rebuilds the variant memberships offline and checks saved provenance, receipts, questions and metrics.

```powershell
$env:PYTHON_DOTENV_DISABLED = '1'
$base = Join-Path $env:LOCALAPPDATA 'EIH\isolated-evaluation'
$digest = '88fee2006505630b3eddaff0516b6b8de2f96c2773261beb5436576ae5fe4c48'
& .\.venv310\Scripts\python.exe -B evaluation/review_frozen_variants.py `
  --checkout 'C:\Projects\eih-live-eval' `
  --plan "$base\variant-instance\plan-8467e9de3b6543ab92d63f3d8f2049d5.json" `
  --plan-sha256 $digest --reports "$base\variant-instance\results-$digest" `
  --baseline "$base\results\eb1d93446823cf34" `
  --probes "$base\results\probes-eih-eval-e198809228f8-2fc9e29d82730a95f5d240c7bdc406428e80e1b2"
```

The committed summaries record hashes and aggregate evidence. A full raw-report audit requires the original local reports. Review the [isolated workflow](isolated_readonly_probes_2fc9e29.md#operator-sequence) if reconstructing the database environment.

## Zero-cost manual answer workflow

1. Open the existing `author.json` in `%LOCALAPPDATA%\EIH\isolated-evaluation\results\eb1d93446823cf34\manual-answer-review`. Using the numbered passages, fill `answer` and `abstain` for each of the 45 IDs. Cite supporting passages inline with `[n]`.
2. After the author finishes, a reviewer matches IDs in `reviewer.json` and fills the correctness, grounding, citations, and abstention ratings. Use binary ratings, with citations marked inapplicable for abstentions. Keep the reference packet with the reviewer during authoring.
3. Record counts and denominators for each rating. For abstention recall, count abstentions among the 12 unanswerable questions. Record abstentions among the 33 answerable questions separately. These are manual answer results on the existing vector baseline passages. Record the packet's vector report SHA-256 with the scores.

## Security and release readiness

The evaluation target is isolated, role-restricted, and attested before reads. Saved evidence covers all 28 runs. Targeted recovery tests and disposable PostgreSQL cases exercise the release path. Use the app on loopback with trusted data for research or demos. The app API lacks user authentication and per-user document or conversation authorization, and request limits are process-local. Public deployment requires those controls and a deployment security review. Manual answer scores remain pending.
