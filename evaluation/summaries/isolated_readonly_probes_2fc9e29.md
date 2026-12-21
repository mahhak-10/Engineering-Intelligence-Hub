# Read-only probe review

The [machine-readable comparison](isolated_readonly_probes_2fc9e29.json) records all seven verified reports and their SHA-256 hashes. Each completed report has 45 questions. Verification matched the publication, baseline checkpoint, question set, run labels, retrieval settings, and returned chunk metadata against the frozen corpus. Metrics were recomputed from the ranked source paths. Instance provenance comes from the run directory and guarded runner configuration.

| Configuration | Native depth | Hit at depth | MRR at depth | Source recall at depth | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original vector, cap 2 | 10 | 87.88% | 0.6697 | 77.27% | 1.108 s / 1.526 s |
| Vector, cap 2 | 3 | 75.76% | 0.6515 | 69.70% | 1.015 s / 1.219 s |
| Vector, cap 2 | 5 | 75.76% | 0.6515 | 70.71% | 1.137 s / 1.503 s |
| Vector, cap 2 | 8 | 87.88% | 0.6697 | 74.49% | 1.618 s / 2.628 s |
| Vector, uncapped | 5 | 75.76% | 0.6515 | 69.70% | 1.401 s / 3.780 s |
| Vector, cap 1 | 5 | 84.85% | 0.6763 | 73.48% | 1.574 s / 1.864 s |
| Keyword, cap 2 | 5 | 60.61% | 0.4152 | 52.02% | 0.865 s / 0.992 s |
| Hybrid, cap 2 | 5 | 57.58% | 0.4258 | 52.53% | 1.585 s / 1.842 s |

**Keep vector at k=10, cap 2 for maximum measured source coverage.** Vector at **k=5, cap 1** is the best measured five-result configuration and has the highest measured MRR. It found a relevant source for 28 of 33 answerable questions, improving Hit@5 by 9.09 percentage points and source recall@5 by 2.77 points over cap 2 at the same depth. Its measured median was 0.438 s higher than the k=5, cap-2 run. The original k=10 run found 29 of 33 answerable questions and retained the highest source recall. Cap 1 at k=10 was untested.

Compared at the same depth, the k=3, 5 and 8 cap-2 probes match the original vector report's hit rate, MRR and source recall. At k=5, removing the cap reduced source recall by 1.01 percentage points with the same hit rate. All seven probes covered every expected source for only 1 of 11 multi-source questions. Single-run latency includes database verification, retry time and machine-load variation. This review reports the actual result depth and records equal-depth comparisons in the JSON.

**q040** in the uncapped run took **321.038 s** across the operator-reported timeout and retry. The runner measures from before the first attempt to after successful retrieval. The report retains the combined duration, with no per-attempt duration or server timeout cause. The uncapped mean was **8.754 s** for all 45 rows and **1.656 s** when q040 alone is excluded. The corresponding p95 values are **3.780 s** and **3.470 s**. Keep the full-run values as the primary record. The exclusion shows how much a single retry can influence this comparison.

## Operator sequence

All seven probe reports are saved. From the primary checkout, use Windows PowerShell 5.1 to switch the clean evaluation worktree to the reviewed variant implementation. Keep the pinned model in place:

```powershell
$checkpoint = 'c1c7d1801550dd50cf503a0b05755926336209df'
$evalRoot = 'C:\Projects\eih-live-eval'
$status = @(git -C $evalRoot status --porcelain --untracked-files=all)
if ($LASTEXITCODE -or $status.Count) { throw 'The evaluation worktree must be clean.' }
git -C $evalRoot switch --detach $checkpoint
if ($LASTEXITCODE) { throw 'Could not select the reviewed checkout.' }
powershell.exe -NoProfile -File .\integration\evaluation\run_frozen_variants.ps1 -Checkpoint $checkpoint -StopBaselineForPlan -ValidateBeforePlan
if ($LASTEXITCODE) { throw 'Disposable validation or read-only planning failed.' }
```

Omit `-StopBaselineForPlan` if the baseline service is already stopped. The switch verifies ownership and topology before stopping the baseline container by ID. It preserves the baseline volume and results. Validation uses a fresh disposable fixture with synthetic data and verified cleanup. Planning then bootstraps or resumes the separate persistent variant volume and prints a read-only plan. Both deployments use the loopback port sequentially. Persistent variant publication remains gated.

Review the plan path, canonical SHA-256, distinct instance ID, and destination states. **After explicit approval**, supply those exact values to the second invocation:

```powershell
powershell.exe -NoProfile -File .\integration\evaluation\run_frozen_variants.ps1 -Checkpoint $checkpoint -ApprovedPlanPath '<reviewed-plan-path>' -ApprovePlanSha256 '<approved-sha256>' -Resumable
```

The variant publisher uses the separate instance's DPAPI record, verifies both restricted roles and persistent identity, and refuses any database containing a `bench_` schema. Apply rechecks the digest, hook inventory and destination fingerprints under transaction locks. It can commit new `abl_` schemas as one batch, or verify and reuse exact existing variants from a fresh reviewed plan. Retrieval uses the reader account and verifies active and backup membership and vectors in each transaction before querying the variant. The [18 verified reports](isolated_variants_c1c7d18.md) retain per-question results, retrieval metrics and latency.

For an interrupted evaluation after publication, add `-EvaluationOnly` to the same `-Resumable` invocation. It requires the existing publication receipt and opens only verified reader transactions. Complete reports are validated and skipped, and each missing variant resumes from its saved question prefix. The new query-only latency excludes snapshot setup.
