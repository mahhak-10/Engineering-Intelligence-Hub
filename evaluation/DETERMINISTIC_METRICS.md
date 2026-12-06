# Deterministic Evaluation Metrics

This foundation implements a standard-library-only, provider-independent
evaluation contract in `evaluation/metrics.py`. It does not initialize the
backend, database, provider SDK, embedding model, or live application.

## Input contract

`SCHEMA_VERSION = "eih-evaluation-input/v1"` and
`METRIC_CONTRACT_VERSION = "eih-deterministic-metrics/v2"`.
Version 2 corrects material-claim counting and separates reviewed-claim
support rates from unknown or unreviewed annotations. The supplemental
benchmark retains its original v1 dataset annotation; generated reports state
both the active metric contract and the benchmark-declared contract version.

`EvaluationItem` carries:

- Question ID, optional answerability label, retrieval mode, and requested top K.
- Separate expected and ranked document identities.
- Separate expected and ranked chunk identities.
- Optional explicit graded chunk relevance.
- Explicit outcome: answer, abstain, or operational_error.
- Declared citation indices and available original one-based source positions.
- Optional reviewed answer label.
- Optional claim annotations.
- Optional research scope.
- Optional latency and operational error classification.

`ReproductionMetadata` is optional and caller-supplied. Missing values are not
fabricated. Git HEAD and dirty-worktree state are never inferred internally.

## Retrieval metrics

Expected and ranked identities are exact canonical strings. Duplicate expected
IDs and duplicate ranked IDs do not inflate counts. Reciprocal rank uses the
original ranked position, so a duplicate before a relevant result is not removed
or renumbered.

For top K:

- Hit@K: 1 if a distinct expected identity occurs in the first K positions.
- Precision@K: distinct relevant identities in the first K positions / K.
  Fewer than K results does not fabricate a denominator change.
- Recall@K: distinct relevant identities in the first K positions /
  distinct expected identities.
- Reciprocal rank: 1 / first relevant original rank, or 0.
- All-relevant-sources@K: 1 only if every distinct expected identity occurs
  in the first K positions.
- nDCG@K: implemented only with an explicit identity-to-grade mapping.
  Duplicate identities receive gain at the first occurrence and zero thereafter.

Missing ground truth, empty ground truth, invalid identities, invalid K,
missing ranked results, and operational failures are unavailable or excluded
with explicit reasons. Answering an unanswerable question does not add a
retrieval ground-truth identity. Retrieval aggregates are macro per-question;
document and chunk results are separate.

## Structural citations

Declared citation indices preserve original one-based identities. Valid unique
references are positive, non-boolean integers present in available positions.
Out-of-range positive integers are unavailable references, not replacements.
Booleans, floats, strings, zero, and negative values are malformed.

The structural validity rate is valid unique references divided by unique
declared references. Duplicate, malformed, missing, empty, and unavailable
citation metadata remain distinguishable. This metric measures position
validity only; it does not assert semantic support.

## Claim support

Claim annotations are explicit. Each claim has a unique nonempty identity,
boolean material status, support status, optional citation IDs, and optional
`requires_evidence`. Missing citation IDs mean no citations; missing
`requires_evidence` defaults to `true`. If supplied, citation IDs must be a
list of positive, non-boolean integers. A positive citation ID may be
unavailable in the answer's source mapping; it remains a valid annotation
value, while observation-level declared-citation validity reports unavailable
source positions separately. Support statuses are `supported`,
`partially_supported`, `unsupported`, `unknown`, and `unreviewed`.

Material-claim count includes only claims explicitly marked `material=true`.
Evidence-requiring claims are the material claims whose `requires_evidence`
is true. Reviewed claims are evidence-requiring claims with supported,
partially-supported, or unsupported status. The three support rates use the
reviewed-claim denominator; citation coverage uses the evidence-requiring
denominator. Unknown and unreviewed evidence-requiring claims are counted
separately and excluded from reviewed support rates. Non-material claims do
not affect support rates or the unknown/unreviewed metric.

Reported values are:

- Material claim count.
- Claims requiring evidence.
- Citation coverage among evidence-requiring claims.
- Reviewed claim count.
- Fully supported, partially supported, and unsupported rates among reviewed
  claims.
- Unknown or unreviewed claim count.
- Total annotation count and annotation availability status.

Missing, empty, or invalid semantic annotations produce unavailable metrics.
Partially supported claims are not fully supported. Unknown claims are not
reclassified as unsupported. Citations present on a claim do not imply that
the citations actually support it.

The supplemental runner validates observed claim annotations before computing
metrics. `claim_id`, `material`, and `support` are required; claim identities
must be unique within an observation. Malformed annotations invalidate their
observation with a field-specific diagnostic rather than being coerced or
given synthetic defaults.

## Abstention

Unanswerable is the positive abstention class:

- TP: unanswerable and abstains.
- FP: answerable and abstains.
- FN: unanswerable and answers.
- TN: answerable and answers.

Precision, recall, F1, answer coverage, answerable-question coverage, false
abstention rate, and answer rate on unanswerable questions use completed
outcomes only. Operational failures are separately counted and excluded.
Answering a benchmark-labeled unanswerable question is not relabeled as
hallucination. Human or external correctness judgment is required for that
stronger classification.

## Answer correctness

Reviewed labels are correct, partially_correct, incorrect, and unreviewed.
The module reports counts, review coverage, and correctness among reviewed
answers. Partial correctness receives no fractional credit. Unreviewed answers
are not correct. Abstentions are not generated-answer errors without a
separate task-success rubric.

## Missing data and scope

Missing annotations remain unavailable rather than becoming zero. Empty
annotations are separately identified. Duplicate question IDs are reported.
NaN and infinity are rejected by `strict_json_dumps`, which is equivalent to
strict JSON serialization with `allow_nan=False`.

`Scope` supports unfiltered, repository, document_type, source_path, combined,
and unknown metadata. Scope labels are explicit and never inferred from
retrieved documents.

## Synthetic report

`synthetic_report()` contains:

- Answerable answered, answerable abstained, unanswerable abstained.
- Unanswerable answered, and operational failure.
- Citation gap at unavailable citation index 2.
- Missing semantic annotations and one explicitly unsupported claim.
- Duplicate chunk rank IDs.

The synthetic confusion matrix is TP=1, FP=1, FN=1, TN=1. Abstention precision,
recall, and F1 are 0.5. Operational failure rate is 1/6. The synthetic values
are only an implementation fixture, not measured EIH performance.

## Offline test

```powershell
$env:PYTHON_DOTENV_DISABLED = '1'
$env:DATABASE_URL = ''
$env:SUPABASE_URL = ''
$env:LLM_API_KEY = ''
$env:OPENAI_API_KEY = ''
$env:LLM_BASE_URL = ''
$env:PYTHONDONTWRITEBYTECODE = '1'
python -m unittest discover -s tests -p test_evaluation_metrics.py -v
```

Run this command twice to verify deterministic output. It imports no backend
modules and needs no provider, database, credentials, or network access.

## Planned integration

Future live runners may translate existing result rows into `EvaluationItem`
instances. This module does not alter existing evaluation scripts or historical
schemas. nDCG, claim support, and external correctness aggregation require
explicit annotations; automatic claim extraction and a new judge are out of
scope.
