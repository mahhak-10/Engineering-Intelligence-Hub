# Frozen incident corpus provenance

## Historical revision

The three historical incident files first appeared together in commit
`8837a4aa460522922de8719258f5c69413c40f14`. In the same commit,
`scripts/build_manifest.py` classified the directory as synthetic incidents.
That classification does not identify the authors, establish how they created
the reports, or rule out private source material. Original authorship and
source attribution remain unresolved.

The historical artifacts are recoverable at
`a6231f37f12ecf5cd138d556c1fc1f2343e29879`. The historical corpus identity is
`34da94994531a5a00b6232ccc74cd8d0e22cdfd11f7e1f67d35619fc820720b1`.
Its publication identity is
`38ed314c813d561b10ae5e7e2717d51941a8bf9b71ac41918ab3e9549d3f4721`
and its schema is `bench_38ed314c813d561b`. Historical evaluation results
remain attached to that revision. The old version 3 staging plan is obsolete.

## Approved synthetic revision pending checkpoint

The replacements were independently authored for this benchmark using general
technical knowledge and public Axios and Requests behavior. No real
organization, production incident, private source or customer data was used.
Each source identifies itself as fictional synthetic benchmark material.
The scenarios cover Axios interceptor classification, Requests timeout and
pool behavior, and certificate-chain diagnosis in Requests and Axios.

The three existing source paths and manifest records are retained. The
deterministic incident chunker generated 10 Axios chunks, 10 Requests chunks,
and 13 TLS chunks. It uses section ordinals and leaves line ranges null.
The other 608 JSONL records remain byte-identical in the working artifact.
All 44 documents, 641 chunks, 28 required sources and 45 questions are
represented. The five incident-linked question IDs and their source paths
are preserved. q030, q031, and q033 have new reference answers. q030 also
removes the historical service name. q019 and q032 retain their wording and
reference answers. Historical review judgments and metrics remain historical.

Run `python -B -m scripts.review_frozen_corpus` for a review-only identity
report. The proposed corpus SHA-256 is
`0d6df007f6965a0ef528194d74b73a3ae739882769992d6d78418d04f6c97a18` and the
proposed publication SHA-256 is
`89a0b6dee9d09b81db43bbe11e345f171217d05509d9e46fb449f1ff50fb2411`, which
selects `bench_89a0b6dee9d09b81`.

The project owner approved this revision for local benchmark use in Step
99.1.14B.4C.3. `approved_benchmark_recipe.json`, `APPROVED_CORPUS`, and the
PowerShell runner's full publication pin bind the new identity. Benchmark
routing derives its schema and publication identity from those digests.
The recipe identity and assets do not change. Offline preview can report this
approved working draft, but live inspection and apply still require a clean
committed checkout. After a separately approved checkpoint and worktree
synchronization, obtain a fresh staging inspection and approval digest.
The revision grants no managed-platform role exception or staging publication
authorization. Historical results and review judgments remain bound to the
historical revision and require a new run or review for this one.
