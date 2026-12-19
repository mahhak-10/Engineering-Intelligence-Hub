# Read-only probe review

The [machine-readable comparison](isolated_readonly_probes_2fc9e29.json) records four verified reports and three missing reports from the operator's results directory. Verification matched the publication, baseline checkpoint, question set, run labels, retrieval settings, and returned chunk metadata against the frozen corpus. Metrics were recomputed from all ranked source paths. The instance binding comes from the directory and the guarded runner configuration. Probe files do not contain independent Docker attestations or completion receipts. Their current hashes are recorded here.

| Configuration | Native depth | Hit at depth | MRR at depth | Source recall at depth | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original vector, cap 2 | 10 | 87.88% | 0.6697 | 77.27% | 1.108 s / 1.526 s |
| Vector, cap 2 | 3 | 75.76% | 0.6515 | 69.70% | 1.015 s / 1.219 s |
| Vector, cap 2 | 5 | 75.76% | 0.6515 | 70.71% | 1.137 s / 1.503 s |
| Vector, cap 2 | 8 | 87.88% | 0.6697 | 74.49% | 1.618 s / 2.628 s |
| Vector, uncapped | 5 | 75.76% | 0.6515 | 69.70% | 1.401 s / 3.780 s |
| Vector, cap 1 | 5 | — | — | — | 14 verified progress rows |
| Keyword, cap 2 | 5 | — | — | — | Report absent |
| Hybrid, cap 2 | 5 | — | — | — | Report absent |

Vector at **k=10, cap 2** remains the best measured overall configuration. Compared at the same depth, the k=3, 5 and 8 capped probes match the original vector report's hit rate, MRR and source recall. At k=5, removing the cap reduced source recall by 1.01 percentage points without a hit-rate gain. Each complete probe covered all expected sources on just 1 of 11 multi-source questions. The single-run latency results include database verification, retry time and machine-load variation. These measurements do not isolate the effect of k on latency. The evaluator labels its regular metric columns with fixed cutoffs even when fewer results were requested. This review uses the actual output depth and makes equal-depth comparisons separately.

**q040** in the uncapped run took **321.038 s** across the operator-reported timeout and retry. The runner measures from before the first attempt to after successful retrieval. The report retains the combined duration, with no per-attempt duration or server timeout cause. The uncapped mean was **8.754 s** for all 45 rows and **1.656 s** when q040 alone is excluded. The corresponding p95 values are **3.780 s** and **3.470 s**. Keep the full-run values as the primary record. The exclusion shows how much a single retry can influence this comparison.

## Operator sequence

First, leave the evaluation worktree at `2fc9e29` and run from the primary checkout. The probe runner verifies saved reports before loading credentials, skips the four complete runs, and resumes the cap-1 checkpoint:

```powershell
powershell.exe -NoProfile -File .\integration\evaluation\run_readonly_probes.ps1 -InstanceId eih-eval-e198809228f8
```

After the remaining reports are saved, move the clean detached evaluation worktree to the reviewed variant implementation checkpoint. Keep the ignored, pinned model in place. From the primary checkout, use PowerShell 5.1:

```powershell
$checkpoint = git rev-parse HEAD
git -C C:\Projects\eih-live-eval switch --detach $checkpoint
if ($LASTEXITCODE) { throw 'Could not select the reviewed checkout.' }
powershell.exe -NoProfile -File .\integration\evaluation\run_frozen_variants.ps1 -Checkpoint $checkpoint -StopBaselineForPlan -ValidateBeforePlan
```

The optional stop checks the baseline container, network, image, active port and volume ownership, then stops that container by ID. It keeps the baseline volume and results. Omit `-StopBaselineForPlan` if the service is already stopped. The command then runs a fresh, owned disposable synthetic fixture, verifies its cleanup, bootstraps a separate persistent volume and prints a read-only plan. Both deployments use the loopback port sequentially. This stage does not write variant schemas to the persistent instance or generate real embeddings.

Review the plan path, canonical SHA-256, distinct instance ID, and destination states. **After explicit approval**, supply those exact values to the second invocation:

```powershell
powershell.exe -NoProfile -File .\integration\evaluation\run_frozen_variants.ps1 -Checkpoint $checkpoint -ApprovedPlanPath '<reviewed-plan-path>' -ApprovePlanSha256 '<approved-sha256>'
```

The variant publisher cannot connect to the baseline through this script. It uses the separate instance's DPAPI record, verifies both restricted roles and persistent identity, and refuses any database containing a `bench_` schema. Apply rechecks the digest, hook inventory and destination fingerprints under transaction locks. It can commit new `abl_` schemas as one batch, or verify and reuse exact existing variants from a fresh reviewed plan. Retrieval uses the reader account and verifies active and backup membership and vectors in each transaction before querying the variant. The 18 reports retain per-question results, retrieval metrics and latency. Comparison of those experiments is pending. No automated deletion is enabled.
