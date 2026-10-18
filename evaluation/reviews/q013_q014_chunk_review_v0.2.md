# q013 and q014 chunk-level review

Date: 2026-10-18
Judgments: `evaluation/reviews/chunk_judgments_v0.2.json`
Candidate runs: `evaluation/results/chunk_eval_v0.2/candidates_vector.json` and `candidates_hybrid.json`

The frozen question text and `expected_sources` were not changed. Relevance grades are chunk-specific: 2 = direct evidence, 1 = useful supporting context, 0 = reviewed but not relevant.

## q013 — Credentials extension points

Relevant evidence:

- Requests `Custom Authentication` (`0e3c3ae…`, grade 2) says an `auth` callable can modify the prepared request and demonstrates an `AuthBase` subclass. `AuthBase.__call__` (`ffdb1bd…`, grade 2) and `HTTPDigestAuth.__call__` (`fbaa7de…`, grade 1) provide implementation context.
- Axios `InterceptorManager.use` (`ff00e3d…`, grade 2) registers the fulfilled callback. The README `Interceptors` passage (`359e2e1…`, grade 2) shows a request callback receiving and returning request config. `Axios._request` (`3a4921e…`, grade 1) shows registered request interceptors entering the request chain.
- Requests `Authentication > Other Authentication` (`29aa764…`, grade 1) and `New Forms of Authentication` (`d55bc9f…`, grade 2) support the Requests side. Other same-path chunks such as the HTTP Verbs example were judged irrelevant to this extension-point question.

Ranked evidence:

| Mode | First relevant | Direct evidence in top 10 | What appeared |
| --- | ---: | --- | --- |
| Vector | 2 | No | Features list at rank 2 and `Axios._request` at rank 3 are supporting context; Requests “Other Authentication” appears at rank 9. |
| Hybrid | 4 | Yes, Requests only | Requests “New Forms of Authentication” appears at rank 4. No Axios request-interceptor evidence appears in the top 10. |

Finding: this is a real retrieval miss, especially for the Axios half of a multi-library question. The expected `InterceptorManager.js` path is plausible, but the most explanatory Axios passage is the README interceptor example; `InterceptorManager.use` alone only shows callback registration.

## q014 — Transport failure surfacing

Relevant evidence:

- Requests `RequestException` (`8b8e648…`, grade 2) and `ConnectionError` (`c9449cf…`, grade 2) establish exception types. `HTTPAdapter.send` (`724c7a8…`, grade 2) is relevant to transport exception translation. The Quickstart `Errors and Exceptions` passage (`928c3f7…`, grade 2) summarizes the public behavior.
- Axios `AxiosError.constructor` (`b558726…`, grade 2) and `AxiosError.from` (`7000ac8…`, grade 2) show the error fields and wrapping of adapter failures. `dispatchRequest.onAdapterRejection` (`bdd0981…`, grade 1) preserves the adapter rejection.
- A generic migration-guide catch/rejection example is supporting context (grade 1), not proof of transport-specific classification.

Ranked evidence:

| Mode | First relevant | Direct evidence in top 10 | Direct chunks found |
| --- | ---: | --- | --- |
| Vector | 1 | Yes | `AxiosError.from` at rank 10; no Requests exception or adapter chunk. |
| Hybrid | 2 | Yes | `AxiosError.from` at rank 8 and Requests `HTTPAdapter.send` at rank 10; Requests exception hierarchy and Axios adapter-rejection chunk are absent. |

Finding: hybrid has better cross-library top-10 coverage for q014, but direct evidence remains late. Both modes over-rank generic error-handling passages for a question asking specifically about transport failures.

## Evaluation-label implications

These judgments are stored separately from the frozen source-path labels. A hit on a broad expected path does not receive credit unless the retrieved chunk supports the question. The ranking issue is confirmed for q013 and q014; no labels were silently changed to make either mode score better.
