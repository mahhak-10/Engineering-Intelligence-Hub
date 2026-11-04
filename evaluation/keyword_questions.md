# Frozen benchmark questions with identifier or error-string content

This is an index over the frozen `evaluation/questions.json`; it does not alter question text, expected sources, or answers. Retrieval ranks below come from the Day 10 vector baseline and keyword run (source cap 2, k=10).

| ID | Identifier/error string in question or reference answer | Vector first expected-source rank | Keyword first expected-source rank |
|---|---|---:|---:|
| q006 | `raise_for_status`, `HTTPError`, `4xx`, `5xx` | 2 | 2 |
| q022 | `ConnectionError`, `ReadTimeout`, `ReadTimeoutError`, “Read timed out” | 1 | 1 |
| q023 | Requests `2.27.1`, `2.28.1`, “local issuer certificate” | 1 | 2 |
| q024 | `SSLContext`, `CERT_NONE`, `verify=True`, `verify=False` | 1 | 1 |
| q029 | `adapter=null`, “adapter unavailable” | 1 | 4 |
| q032 | `401`, timeout/network/response/cancellation error classes | 1 | 8 |
| q014 | `AxiosError`, exception hierarchy, rejected promise/error codes | miss | 2 |

Keyword search recovered q014 where vector missed the expected source. q010 and q018 also flipped from vector path misses to keyword hits at ranks 9 and 10, respectively, though they are broad concept questions rather than literal-identifier checks. The keyword mode is complementary; overall frozen path metrics remain lower than vector. The frozen evaluation remains unchanged.
