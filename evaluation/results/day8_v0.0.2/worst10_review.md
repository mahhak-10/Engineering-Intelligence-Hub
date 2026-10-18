# Ten worst retrieval outcomes — hybrid, source cap 2

Ranked by missing the frozen expected source in top 10 first, then by lower expected-source rank. This is diagnostic, not ten confirmed relevance failures: the frozen source-path labels include known mismatches.

| Question | First expected source rank | Top-1 similarity | Diagnosis and one next opportunity |
|---|---:|---:|---|
| q014 | miss | 0.749 | Likely genuine ranking gap plus narrow labels: generic README examples/error types outrank exception mapping. Test one targeted reranker for transport exception/error wrapping against the validated chunk qrels. |
| q007 | miss | 0.761 | Path-label false negative: direct Axios timeout chunks are in first-steps.md and issue 5346, while frozen expected features.md is a short feature list. Top-ranked README interceptor material is a ranking distraction; broaden only a separately versioned qrels copy. |
| q004 | miss | 0.773 | Path-label false negative: ranks 1-2 are directly relevant Requests documentation (Prepared Requests and Custom Authentication); the frozen expected path only allows code/auth.py. Evaluate chunk relevance separately. |
| q008 | miss | 0.785 | Path-label false negative: README Interceptors at rank 1 explicitly shows .eject(id), which answers the question; frozen expected source is the implementation manager file. Not an answer-quality miss. |
| q009 | miss | 0.864 | Path-label false negative: README config precedence at rank 1 answers precedence; frozen label requires mergeConfig.js. Add alternative supporting sources only to an audit version. |
| q017 | miss | 0.872 | Mostly label/source-form mismatch: README interceptor docs at ranks 1-2 explain wrapping and order, but frozen labels require implementation files. Measure chunk relevance before tuning. |
| q006 | 8 | 0.733 | Expected quickstart explanation appears only at rank 8 after generic docs. Test exact identifiers raise_for_status, HTTPError, and status behavior in one isolated retrieval experiment. |
| q010 | 8 | 0.751 | Cross-library comparison is split across Requests timeout docs and Axios first-steps; the direct Axios evidence is outside frozen expected paths. Evaluate both sides’ direct chunks before judging this a miss. |
| q018 | 8 | 0.769 | The Axios README config precedence chunk ranks first and answers shared defaults; expected code mergeConfig and Requests advanced docs rank lower. This is mostly a path-level miss. |
| q011 | 6 | 0.724 | Multi-part question: connection pooling evidence competes with Axios dispatch semantics and unrelated Axios material. Evaluate separate Requests and Axios subclaims; current path Hit uses any expected file and masks incomplete coverage. |

Change one retrieval setting per experiment; do not treat path misses as chunk relevance labels.
