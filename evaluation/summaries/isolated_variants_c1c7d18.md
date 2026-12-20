# Isolated ablation results

The approved run used checkpoint `c1c7d1801550dd50cf503a0b05755926336209df`, plan SHA-256 `88fee2006505630b3eddaff0516b6b8de2f96c2773261beb5436576ae5fe4c48`, and a dedicated variant instance. The [saved verification receipt and comparisons](isolated_variants_c1c7d18.json) record all 18 published schemas and 18 independent reader verifications. All three dedicated [baseline reports](isolated_baseline_2fc9e29.md) still match their completion receipts and all [seven probes](isolated_readonly_probes_2fc9e29.md) passed verification.

Thirteen saved variant reports contained all 45 questions in order and matched the approved content, returned chunk metadata, and recomputed metrics. Five expected files were absent from the results directory when reviewed: `sourcecap_2`, `vector_500_no_header`, `keyword_only`, `hybrid`, and `hybrid_header`. The publication receipt establishes schema and vector verification. Evaluation completeness is determined from the individual files.

| Experiment | Chunks | k | Hit at k | MRR | Source recall at k | Multi-source complete |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 300 tokens | 483 | 5 | 75.76% | 0.6894 | 69.70% | 1/11 |
| 500 tokens | 277 | 5 | 78.79% | 0.6364 | 67.42% | 0/11 |
| 800 tokens | 172 | 5 | 75.76% | 0.6753 | 66.41% | 1/11 |
| Overlap 0 | 249 | 5 | 81.82% | 0.6904 | 72.47% | 1/11 |
| Overlap 50 | 277 | 5 | 78.79% | 0.6364 | 67.42% | 0/11 |
| Overlap 100 | 305 | 5 | 75.76% | 0.6187 | 68.18% | 0/11 |
| Header on | 277 | 5 | 78.79% | 0.6364 | 67.42% | 0/11 |
| Header off | 271 | 5 | 63.64% | 0.5056 | 58.08% | 0/11 |
| Top 3 | 277 | 3 | 66.67% | 0.6061 | 62.63% | 0/11 |
| Top 5 | 277 | 5 | 78.79% | 0.6364 | 67.42% | 0/11 |
| Top 8 | 277 | 8 | 87.88% | 0.6515 | 77.02% | 1/11 |
| Uncapped | 277 | 5 | 78.79% | 0.6333 | 67.42% | 0/11 |
| Cap 1 | 277 | 5 | 87.88% | 0.6717 | 76.01% | 1/11 |

**Default for coverage** remains the verified 641-chunk vector baseline at k=10 and cap 2 (87.88% Hit@10, 77.27% source recall). **Best observed five-result candidate** is vector with 500-token chunks, 50-token overlap, headers on and cap 1. It tied the baseline hit rate with five results and exceeded the best five-result control on the original corpus (84.85% hits, 73.48% recall). That control had higher MRR (0.6763 vs 0.6717). Both 87.88% configurations missed four questions, with different miss sets.

In the controlled chunk sweep, 500-token chunks with headers and zero overlap produced the strongest measured overlap setting (81.82% hits, 72.47% source recall, 0.6904 MRR). Zero overlap combined with cap 1 was untested. Header removal reduced all three ranking metrics at the fixed 500-token, 50-overlap, cap-2 setting. Chunk sizes trade hit rate against early rank and coverage. Multi-source completeness remained at most 1 of 11. Latencies are single-run measurements that include independent database verification and differ across corpora and instances.

## Remaining release evidence

- Locate the five missing reports. If the approved output directory is incomplete, the same digest-bound `-Resumable` command in the [operator guide](isolated_readonly_probes_2fc9e29.md) verifies the existing variants and saves only missing evaluations. Completed reports and the baseline remain available.
- For zero-cost answer review, use the [existing packet workflow](isolated_baseline_2fc9e29.md#zero-provider-cost-answer-review). Manual scores remain pending.
- The isolated retrieval benchmark is reproducible locally. Public multi-user deployment still needs authentication, per-user ownership and shared rate limiting.
