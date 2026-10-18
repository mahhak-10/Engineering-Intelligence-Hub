# Evaluation Data-Quality Review

Date: 2026-10-15
Frozen evaluation: evaluation/questions.json
Original baseline: evaluation/results/baseline_v0.0.2.json

## Q007 — Axios timeout
Finding: The expected source, axios_corpus/docs/features.md,
only lists timeouts. Detailed timeout behavior is present in
axios_corpus/README.md.
Proposed action: Review expected-source correction to README.md.

## Q010 — Requests versus Axios time limits
Finding: Requests timeout details are supported by quickstart.rst
and advanced.rst. Axios timeout units, abort behavior, and default
are documented in axios_corpus/README.md, not adequately in features.md.
Proposed action: Review expected-source correction to README.md.

## Q014 — Transport failures
Finding: Not yet verified.
Action: Keep labels unchanged pending inspection.

## Q018 — Shared defaults
Finding: Requests advanced.rst supports session defaults and
method-level overrides. Axios code/mergeConfig.js is a plausible source.
Action: Keep labels unchanged pending further retrieval review.

## Q026 — Default-agent stack overflow
Finding: The expected issue file axios-issue-370.md describes
cancellation/error handling, not the default-agent stack-overflow
scenario. Searches of knowledge_base, evaluation, and tracked project
files did not locate supporting issue evidence. The migration-guide
Stack Overflow link is unrelated.
Action: Mark as unresolved source gap. Do not silently edit the
frozen question, expected source, or original baseline.

## Baseline integrity
The frozen evaluation and original baseline remain unchanged.
Any corrected evaluation must use a separate versioned file and
must document each change.

## 2026-10-18 verification and retrieval experiment

The six-question review was checked against the current chunk file and
corpus documents. The frozen `evaluation/questions.json` was left unchanged.

- **Q007 — Axios timeout:** `docs/features.md` only lists “Timeouts”; it does
  not support the reference answer's millisecond, abort, and default behavior.
  The Axios `code/index.js` default comment gives the direct answer, and
  `docs/first-steps.md` gives the usage example. The hybrid run retrieved
  `docs/first-steps.md` at rank 7, but missed the current expected path.
- **Q010 — Requests versus Axios time limits:** Requests `quickstart.rst` and
  `advanced.rst` support the two timeout forms. Axios `docs/features.md` is
  still too broad; `docs/first-steps.md` is the better docs source. The current
  hybrid run retrieved that Axios source at rank 2 and Requests `advanced.rst`
  at rank 8, so the current gold source list produced a rank 8 hit.
- **Q013 — Credentials extension points:** Requests `advanced.rst` and
  `code/auth.py` are relevant. Axios `InterceptorManager.js` implements the
  interceptor registration mechanism, while `Axios.js` shows request
  interceptors being applied. The hybrid run retrieved Requests custom-auth
  documentation at rank 4 and the broader Axios interceptors README chunk at
  rank 1. Keep under review because the gold set mixes implementation and
  documentation sources.
- **Q014 — Transport failures:** The Requests exception/adapters and Axios
  `AxiosError.js`/`dispatchRequest.js` labels remain plausible for the question.
  None appeared in the top 10 of the current hybrid run; treat this as a
  retrieval miss pending a focused code-query investigation.
- **Q018 — Shared defaults:** Requests `advanced.rst` and Axios
  `mergeConfig.js` remain plausible. Requests `advanced.rst` appeared at rank
  6 in the current run; the Axios `mergeConfig.js` source was not in the top
  10. This is a partial retrieval miss for a two-library question.
- **Q026 — Default agent stack overflow:** The upstream
  [Axios issue #370](https://github.com/axios/axios/issues/370) is titled
  “Stack overflow error when overwriting a default `agent` option” and
  describes recursive config merging of circular agent objects. The local
  `knowledge_base/issues/axios/axios-issue-370.md` instead describes request
  cancellation. This is a corpus provenance/content mismatch, not evidence
  that the source identifier is wrong. The frozen label was not changed.

### Hybrid ranking experiment

Compared the existing per-source cap of 2 with a cap of 1. The cap-1 run was
completed against all 45 questions and saved under
`evaluation/results/experiments/hybrid_cap1/`.

| Metric (33 answerable questions) | Cap 2 | Cap 1 |
| --- | ---: | ---: |
| Hit@1 | 0.3939 | 0.3939 |
| Hit@3 | 0.5152 | 0.5758 |
| Hit@5 | 0.6061 | 0.7273 |
| Hit@10 | 0.7879 | 0.9091 |
| MRR | 0.4965 | 0.5252 |
| Mean latency | 3.04 s | 2.44 s |

The experiment improved Hit@3/5/10 and MRR without changing Hit@1. The
latency difference is observational and may reflect database variance. The
cap is now 1 in `backend/retrieval.py`. Compare this result with the saved
vector baseline before promoting hybrid mode as the default: vector baseline
Hit@1/5/10 was 0.5758/0.7576/0.8182, MRR 0.6556, mean latency 2.38 s.

These scores are provisional because current path-level labels create both
false negatives and false positives. Under cap 1, q007 retrieves the relevant
`docs/first-steps.md` chunk at rank 6 but gets no credit because its expected
source is `docs/features.md`. q013's reported rank-3 hit is an unrelated
“HTTP Verbs” chunk from the expected `advanced.rst` path; the relevant custom
authentication chunk is in a different file. q026 gets a reported rank-8 hit
on a same-named local issue document whose text is about cancellation, not
default agents. q018 retrieves the Requests Session source but not the Axios
`mergeConfig.js` source. Use a versioned corrected evaluation with chunk-level
relevance (or narrower expected passages) before treating the aggregate score
as a reliable quality measure.

## 2026-10-18 pooled chunk-relevance audit

Added a separate six-question chunk judgment set at
`evaluation/reviews/chunk_judgments_v0.1.json`. The frozen 45-question file
and earlier baselines/experiments were preserved. Judgments use 2 for direct
answer evidence, 1 for supporting context, and 0 for an explicitly reviewed
non-relevant chunk. All top-10 chunks retrieved by both modes were pooled and
judged; the evaluator rejects unjudged retrieved chunks. The positive set is
curated and not an exhaustive labeling of all chunks.

The local q026 issue #370 document was corrected to describe the upstream
default-agent overwrite / circular-reference merge stack overflow, then the
641-chunk corpus was reindexed. q026's frozen question and expected path were
not edited. This audit demonstrates the path-label problem directly: vector
retrieved the issue metadata chunk (title only), while hybrid retrieved the
relevant configuration detail chunk at rank 1.

The q007/q010 expected Axios path `docs/features.md` is too general for
timeout semantics and millisecond timeout configuration. More specific
evidence appears in `docs/first-steps.md`, timeout issue chunks, and the
Axios README. q013's Requests custom-auth evidence is in
`docs/advanced.rst` (Custom Authentication) and
`docs/authentication.rst` (New Forms of Authentication), not the HTTP Verbs
passage that received path-level credit. Axios's interceptor registration
chunk is useful implementation context, but `Axios.js` shows the request
interceptors applied to request config. q014's exception-hierarchy labels are
conceptually valid, but current top-ten results mostly surface adjacent error
handling; q018's README config-precedence and `Axios.js` merge call are also
relevant alongside `mergeConfig.js` and Requests Session material.

Results and ranked chunk excerpts are in
`evaluation/results/chunk_audit_v0.1/`:

| Metric | Vector | Hybrid |
| --- | ---: | ---: |
| Hit@1 | 0.6667 | 0.3333 |
| Hit@5 | 0.8333 | 1.0000 |
| Hit@10 | 0.8333 | 1.0000 |
| Direct Hit@10 (grade 2) | 0.5000 | 0.8333 |
| MRR | 0.7500 | 0.5972 |
| nDCG@10 | 0.3932 | 0.4485 |
| Curated relevant-chunk recall@10 | 0.4722 | 0.5556 |

Hybrid is stronger on this selected audited slice at ranks 5 and 10 and on
graded metrics; vector is stronger at rank 1 and MRR. Six reviewed questions
are not sufficient to promote either retrieval mode as the default. Latency
was recorded but varied with remote database connection/execution time and
should not determine the choice from this run.
