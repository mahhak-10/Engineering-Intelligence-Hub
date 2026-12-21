# Isolated ablation results

The approved run used checkpoint `c1c7d1801550dd50cf503a0b05755926336209df`, plan SHA-256 `88fee2006505630b3eddaff0516b6b8de2f96c2773261beb5436576ae5fe4c48`, and a dedicated variant instance. The [saved verification receipt and comparisons](isolated_variants_c1c7d18.json) record all 18 published schemas and 18 independent reader verifications. All three dedicated [baseline reports](isolated_baseline_2fc9e29.md) still match their completion receipts and all [seven probes](isolated_readonly_probes_2fc9e29.md) passed verification.

All 18 saved variant reports contained all 45 questions in order and matched the approved content, returned chunk metadata, and recomputed metrics. Reader-only recovery retained 14 completed reports and generated only the four outstanding reports. Each recovered variant used one verified repeatable-read snapshot. The saved publication receipt also records independent schema and vector verification for all 18 variants.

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
| Cap 2 | 277 | 5 | 78.79% | 0.6364 | 67.42% | 0/11 |
| Vector, 500 tokens, no header | 271 | 5 | 63.64% | 0.5056 | 58.08% | 0/11 |
| Keyword only | 277 | 5 | 81.82% | 0.5424 | 65.15% | 0/11 |
| Hybrid, no header | 271 | 5 | 57.58% | 0.4101 | 53.03% | 0/11 |
| Hybrid, header on | 277 | 5 | 66.67% | 0.4384 | 62.12% | 0/11 |

**Default for coverage** remains the verified 641-chunk vector baseline at k=10 and cap 2 (87.88% Hit@10, 77.27% source recall). **Best observed five-result candidate** is vector with 500-token chunks, 50-token overlap, headers on and cap 1. It tied the baseline hit rate with five results and exceeded the best five-result control on the original corpus (84.85% hits, 73.48% recall). That control had higher MRR (0.6763 vs 0.6717). Both 87.88% configurations missed four questions, with different miss sets.

In the controlled chunk sweep, 500-token chunks with headers and zero overlap produced the strongest measured overlap setting (81.82% hits, 72.47% source recall, 0.6904 MRR). Zero overlap combined with cap 1 was untested. Header removal reduced all three ranking metrics at the fixed 500-token, 50-overlap, cap-2 setting. Chunk sizes trade hit rate against early rank and coverage. Multi-source completeness remained at most 1 of 11. Latencies are single-run measurements that include independent database verification and differ across corpora and instances.

## Remaining release evidence

- The digest-bound `-Resumable -EvaluationOnly` command in the [operator guide](isolated_readonly_probes_2fc9e29.md) verifies retained reports and evaluates missing questions. A successful question is saved atomically and survives an interruption. One query timeout per invocation can reopen and reverify the snapshot. The four recovered reports mark latency as query-only because snapshot setup is outside the question timer. The earlier reports include reader verification in question latency.
- For zero-cost answer review, use the [existing packet workflow](isolated_baseline_2fc9e29.md#zero-provider-cost-answer-review). Manual scores remain pending.
- The isolated retrieval benchmark is reproducible locally. Public multi-user deployment still needs authentication, per-user ownership and shared rate limiting.
