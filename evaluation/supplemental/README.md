# Supplemental Evidence and Scope Benchmark

This directory contains a development-only, fictional synthetic benchmark for
testing the Step 97.2 deterministic metric contract. It is not upstream
documentation, real held-out data, production corpus data, or a measure of
generalization performance.

## Synthetic corpus

- `corpus.json`: 24 globally unique chunks across 20 synthetic documents.
- `questions.json`: 25 benchmark cases.
- `validate.py`: standard-library-only structural and scope validator.

The corpus is synthetic and uses fictional HTTP, database, authentication,
configuration, and operations behavior. It contains multiple repositories,
multiple chunks per document, duplicate filenames in different repositories,
similar symbols with different meanings, Unicode metadata, and conflicting or
misleading evidence.

Distribution:

- Repositories: synth-http 7 chunks, synth-auth 5, synth-db 5,
  synth-config 4, synth-ops 3.
- Document types: doc 11, code 9, issue 2, incident 2.
- Categories: answer evidence 6, multi-source reasoning 4, research scope 7,
  unanswerable 4, misleading/conflicting evidence 4.
- Scope kinds: repository 17, source path 3, unfiltered 1, combined 3,
  document type 1.
- Answerable: 19; unanswerable: 6.

## Identity and scope contract

Chunk identities are globally unique strings such as `synth:http-doc-1`.
Document identities are canonical `repository|source_path` values. A filename
does not identify a document without repository and path context.

Scopes use exact existing filter semantics:

- `unfiltered`
- `repository`
- `document_type`
- `source_path`
- `combined` with repository, document type, and source path

Combined scopes are AND filters. Evidence references and claim mappings must
resolve inside the selected scope.

## Relevance rubric

- 0: irrelevant to answering the question.
- 1: related background but insufficient evidence.
- 2: useful partial answer-bearing evidence.
- 3: direct or essential answer-bearing evidence.

Binary relevance for Hit, Precision, Recall and MRR is grades 1–3. Exact
answer-bearing ground truth is separately represented by
`expected_answer_chunks`; grade 3 also requires direct evidence.

Unjudged chunks are not present in `relevance_grades` and are not converted
into confirmed irrelevance. An explicitly outside-scope chunk may appear in
the corpus but does not become ground truth unless its scope and grade
annotation authorize it.

nDCG uses the existing gain convention `(2**grade - 1) / log2(rank + 1)`,
with duplicate ranked chunk IDs non-inflating at duplicate positions.

## Ground-truth annotations

Each question includes a stable case ID, category, scope, answerability,
reference answer or abstention rationale, expected documents, expected
answer-bearing chunks, graded evidence, claim IDs, claim evidence mappings,
support status, and annotation rationale.

Observed answer correctness, observed claim support, and observed citation
indices are not present in benchmark ground truth. They must be supplied
separately in simulated outcomes.

Claims distinguish:

- Materiality
- Whether evidence is required
- Evidence chunk mappings
- Supported, partially supported, unsupported, unknown, or unreviewed status

Unknown is not inferred to be unsupported, and an irrelevant chunk does not
become evidence merely because of text overlap.

## Representative examples

- `ev-001`: correct document and direct passage.
- `ev-002`: correct document, but an adjacent passage is insufficient.
- `ev-003`: exact technical symbol in code.
- `ev-004`: a similar symbol name with different runtime behavior.
- `multi-001`: retry policy plus retry implementation are both required.
- `scope-001` / `scope-002`: identical question under matching and unrelated
  repository scopes.
- `scope-005`: exact path restriction excludes the answer-bearing pool code.
- `ua-001`: information absent from the corpus.
- `mislead-001`: keyword overlap and wrong retry facts.
- `mislead-004`: explicit uncertainty where no synthetic authority exists.

## Validator

`validate.py` is a standard-library-only validator. It rejects malformed
schemas, duplicate IDs, unknown documents or chunks, invalid document types,
invalid scopes, relevance grades outside 0–3, evidence outside scope, invalid
answer/rationale fields, and invalid claim mappings. Errors include case IDs
and field names. It does not import or initialize backend application modules.

## Metric compatibility finding

Step 97.2 had no explicit `requires_evidence` field on `ClaimAnnotation`, even
though the contract required it. This was corrected with an optional default
of `True`, preserving existing calls while allowing annotations to mark
non-evidence claims explicitly. A focused regression test was added.
The benchmark dataset remains annotated with
`eih-deterministic-metrics/v1`; its bytes and fingerprint are intentionally
unchanged. The active metric implementation is
`eih-deterministic-metrics/v2`, which corrects material-claim counts and
reports support rates over reviewed evidence-requiring claims. Runner reports
record both contract versions.

Observed claim annotations require a unique nonempty `claim_id`, boolean
`material`, and a recognized `support` value. `citation_ids` is optional and,
when present, must be a list of positive non-boolean integers.
`requires_evidence` is optional and defaults to `true` for compatibility with
the annotation model. Missing citation IDs mean no citations. Positive
citation IDs remain valid annotation inputs even if unavailable in the source
mapping; declared-citation validity reports source-position availability
separately. Invalid semantic fields invalidate the observation and are not
converted into judgments.

## Smoke-test policy

Tests use simulated ranked IDs only. They demonstrate:

- Correct document versus correct or wrong chunk.
- Duplicate retrieval positions.
- One versus both required evidence chunks.
- Scope-excluded evidence.
- Correct/incorrect abstention and operational failure.
- Citation validity independently of claim support.

Smoke-test rankings are explicitly synthetic and do not represent live EIH
retrieval quality.

## Fingerprints

Corpus file SHA256:
`24352f32a9bfbca2fb7ac0e234f16924f789d7a7006788ff54f73917b0433677`

Dataset file SHA256:
`f4f7df8c22a6deb9b808ab5f15112bc4e20b146210da7a2b517bdc0dca4de634`

Old v1 dataset file SHA256:
`5d3002b03ef16ffec4400fc4300997bba13b51ee95936eff5dfd2a1ba30ae092`

Old v1 canonical SHA256:
`1ad2ab02f89b634e3cbbbd418720014ce2753edce2b6e11090937daf2c4fae56`

V2 canonical SHA256:
`2aca6f57fe326ef622e8ad7cd6a19376ed8ab9419a60a1eb7af9da7dd76b7a44`

These fingerprints cover file bytes; JSON canonical fingerprints can also be
computed by `corpus_fingerprint()` and `dataset_fingerprint()` in `validate.py`.

## Offline use

The benchmark is intended for contract-validation development only. It must not
be used to tune production retrieval thresholds or to claim independent
held-out generalization.

## Offline runner

`evaluation/run_supplemental_eval.py` is the standard-library-only integration
runner. It loads and validates the corpus and benchmark, validates observations,
constructs `EvaluationItem` inputs, calls the Step 97.2 metric engine, and
exports a versioned synthetic report. Observation schema v2 requires the
claim-annotation fields and types described above.

Built-in scenarios are:

- `oracle`: required evidence in ideal order, followed by eligible evidence.
- `distractor_first`: eligible distractor/background evidence before required evidence.
- `partial_evidence`: only the first required chunk in suitable cases.
- `no_evidence`: no ranked chunks.
- `operational_failure`: explicit simulated operational error for every case.

CLI examples:

```powershell
python -m evaluation.run_supplemental_eval --scenario oracle --top-k 5
python -m evaluation.run_supplemental_eval --scenario distractor_first --top-k 5 --category multi_source
python -m evaluation.run_supplemental_eval --scenario oracle --top-k 5 --case multi-001 --output report.json
python -m evaluation.run_supplemental_eval --observations observations.json --top-k 5
```

Exactly one built-in scenario or explicit observation file is allowed.
The default CLI source is the `oracle` scenario. No live provider, retrieval,
database, or staging option exists.

The observation file format is:

```json
{"observations":[{"case_id":"ev-001","ranked_chunk_ids":[],"top_k":5,"retrieval_mode":"external-simulation","applied_scope":{"kind":"repository","repository":"synth-http"},"outcome":"answered","declared_citation_indices":[],"available_source_positions":[]}]}
```

Observation validation rejects unknown/duplicate cases, invalid outcomes,
invalid top K, scope mismatches, unknown chunks, malformed citations,
nonfinite values, contradictory operational fields, invalid correctness labels,
and invalid claim annotations. Missing observations are reported separately.
Scope violations remain visible and are not credited.

The report includes:

- Run and observation schema versions
- Scenario and benchmark fingerprints
- Active metric contract version and benchmark annotation contract version
- Requested, observed, missing, invalid, completed, operational, and scope counts
- Primary-category and scope stratification
- Per-question metric views
- Aggregate abstention and reviewed-correctness metrics
- Reproducibility metadata and explicit limitations

## Observation and output safety corrections

Report schema `eih-supplemental-run/v3` distinguishes observation accounting
and only includes validated observations in per-question and eligible
aggregate metrics. Invalid and missing cases remain explicit in coverage
counts and diagnostics; they do not supply metric values. Outcome and latency
summaries within category/repository/scope groups use validated observations
only; requested, invalid, scope-violation, and missing counts remain
diagnostic coverage fields. Valid operational failures remain counted
separately and are excluded from completed-answer and abstention confusion
matrix outcomes.

The report distinguishes:

- submitted observation records
- unique known observed cases
- validated observations
- invalid observations
- missing observations
- unknown and duplicate case IDs
- scope violations
- completed outcomes
- operational failures

`observed_case_count` means the number of unique known case IDs with a
validated observation. Scope-violating observations remain observable
diagnostics but are excluded from scoped quality metrics and abstention
outcomes.

Scope-violating chunks preserve original rank positions. The affected case is
excluded from retrieval and abstention quality metrics for that run. Valid
observations in the same input remain evaluable.

Explicit report files use exclusive creation and `.json` only. Existing files,
directories, environment and Git metadata paths, benchmark/corpus/source paths,
historical result directories, reserved Windows names, and symlink destinations
are rejected. File creation is non-overwriting; parent directories are not
automatically created.

## Staging identity guard contract

No pure staging guard was implemented because existing source and documentation
do not provide an authenticated trusted identity field for
`engineering-hub-staging` / `mwkbmmtispqsqykfajiq`.

Any future guard must validate explicit trusted staging configuration and
remain fail-closed. `DATABASE_URL` parsing alone is insufficient: direct,
session-pooler, and transaction-pooler hosts differ, and a generic pooler host
is not proof of project identity. The guard must run before database/provider
requests and must distinguish preconnection target validation, authenticated
server identity, and read-only staged-corpus verification.

## Python recovery prerequisites

The proposed approved recovery for a missing `.venv310` is:

```powershell
py -3.10 -m venv .venv310
.\.venv310\Scripts\python.exe -m pip install --upgrade pip
.\.venv310\Scripts\python.exe -m pip install -r requirements.txt
```

These commands were not executed. Native extension restrictions require
administrator approval or an approved Python/extension environment; they must
not be bypassed by replacing DLLs or changing Windows Application Control.

## Step 97.5 staging-readiness plan

The live staging entry points remain `evaluation/run_eval.py`,
`evaluation/run_answer_eval.py`, and `evaluation/run_heldout_abstention.py`.
Actual observations would be translated into the v1 observation JSON shape,
keeping benchmark reference annotations separate.

Before live use, staging compatibility must verify:

- Repository, document-type, source-path filter semantics
- Corpus chunk IDs and exact source paths
- Clean Git tree and expected committed revision
- Required environment variables and provider credentials
- Existing database and retrieval services
- Corpus/document compatibility for staged chunks

The synthetic corpus must remain separate from the historical corpus and must
not be ingested for staging evaluation. Live clean-tree safeguards in existing
runners must not be weakened. The accumulated uncommitted work in this session
means HEAD alone does not prove exact source identity; the runner records source
fingerprints and dirty-worktree status.
