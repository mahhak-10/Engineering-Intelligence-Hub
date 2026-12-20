# Verified isolated retrieval baseline

The baseline ran from `2fc9e29d82730a95f5d240c7bdc406428e80e1b2` against the persistent loopback PostgreSQL 16 / pgvector 0.8.2 instance. The operator applied the approved plan and independently verified 44 documents, 641 chunks in each of the active and backup tables, and all 28 required sources. The [machine-readable record](isolated_baseline_2fc9e29.json) binds the plan and publication identities to the three report hashes and per-question source coverage. Original reports are retained under `%LOCALAPPDATA%\EIH\isolated-evaluation\results\eb1d93446823cf34`. Historical benchmark reports remain separate.

All runs used top-k 10 and at most two chunks per source. Hybrid combined vector and legacy keyword results with equal weights and reciprocal rank fusion (RRF k=60). Source metrics cover the 33 answerable questions. The 12 unanswerable questions are included in the saved reports and manual answer review. Latency is measured by the guarded local runner across all 45 questions.

| Mode | Hit@5 | Hit@10 | MRR | Source recall@10 | Misses@10 | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Vector** | **75.76%** | **87.88%** | **0.6697** | **77.27%** | **4** | 1.108 s / 1.526 s |
| Keyword | 60.61% | 69.70% | 0.4283 | 57.58% | 10 | **0.507 s / 0.733 s** |
| Hybrid | 54.55% | 69.70% | 0.4430 | 57.07% | 10 | 1.239 s / 2.084 s |

Keep vector as the default. It found at least one expected source for 29 of 33 answerable questions at k=10. Its 75.76% Hit@5 is below the 80% benchmark target. Keyword is the fastest measured mode. This hybrid configuration gains MRR over keyword and loses source recall, with the same total misses and higher latency.

- **q007** was missed by all three modes. The expected Axios feature documentation was absent from the top ten for the request timeout question.
- Vector also missed **q010** (Requests and Axios timeout comparison), **q014** (transport failure semantics), and **q018** (shared defaults). Each requires multiple sources. The [per-question record](isolated_baseline_2fc9e29.json) identifies which source paths were absent.
- Every mode covered all expected sources for only **1 of 11 multi-source questions**, both at k=5 and k=10. Higher Hit@10 therefore leaves substantial gaps for comparison and synthesis questions. These observations support testing source cap and evidence depth. The reports alone do not establish whether misses originated in candidate generation, ranking or chunk boundaries.

## Read-only retrieval probes

With the existing persistent instance running, execute this from the primary checkout in a clean Windows PowerShell session as the account that prepared the instance:

```powershell
powershell.exe -NoProfile -File .\integration\evaluation\run_readonly_probes.ps1 -InstanceId eih-eval-e198809228f8
```

The script reviews all 18 planned variant memberships locally, then runs seven controls against the published corpus using only the retained encrypted reader credential and the verified instance identity. The controls vary top-k (3, 5, 8), vector source cap (unlimited, 1, 2), and retrieval mode at k=5. They use separate output directories keyed by instance and checkpoint. The guarded runner independently derives reference vectors for verification and never applies the publication again.

The seven verified controls use the approved 641-chunk corpus. The [probe review](isolated_readonly_probes_2fc9e29.md) records the timeout and retry, and the [ablation review](isolated_variants_c1c7d18.md) compares the separately published variants. Legacy cleanup remains disabled.

## Zero-provider-cost answer review

Open `author.json` and `reviewer.json` in the existing `%LOCALAPPDATA%\EIH\isolated-evaluation\results\eb1d93446823cf34\manual-answer-review` folder. If regenerating the packets, run from the primary checkout using the approved Python runtime and supply a fresh output folder:

```powershell
$env:PYTHON_DOTENV_DISABLED = '1'
$results = Join-Path $env:LOCALAPPDATA 'EIH\isolated-evaluation\results\eb1d93446823cf34'
& .\.venv310\Scripts\python.exe -B -m evaluation.review_isolated_baseline $results --manual-output (Join-Path $results 'manual-answer-review')
```

The command verifies report hashes, the frozen corpus and the saved retrieval metrics. It accepts a fresh output folder and generates two packets bound to the verified vector report:

- **Author** uses only the ranked, numbered passages. Write an answer with inline citations such as `[1]`, or record abstention if the passages cannot support the answer. Review all 45 questions.
- **Reviewer** receives the completed answers, the author packet and a separate reference key. Give a binary rating for correctness against the reference, grounding of substantive claims in the supplied passages, validity and support of citations, and appropriateness of abstention. Record abstention on the 33 answerable and 12 unanswerable questions separately. On abstentions, mark citation support as not applicable and report the citation rate over answers making claims.

No database or provider call is needed. Report these separately as human-assisted results. Answer-quality metrics, judged model performance and agreement scores are pending.

## Release status

The project has a reproducible local retrieval baseline, seven verified probes, and 13 verified ablation reports. Remaining release evidence includes five ablation reports and manual answer ratings. For deployment, the README describes the local FastAPI and frontend setup and its current limits. Public multi-user deployment still requires authentication, per-user ownership and shared rate limiting. Pushes, tags and release publication require separate approval.
