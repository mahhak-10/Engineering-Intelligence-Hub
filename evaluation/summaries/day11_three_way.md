# Day 11 — three-way retrieval comparison

Frozen 45-question path-level evaluation; only answerable questions contribute to Hit and MRR. Latency is recorded separately and is sensitive to database/network variability.

## Source cap: 2

- Snapshot commit: `6e9a7035d1e127bf5d56657bcdd1006179b1e659`
- Questions: 45 total; 33 answerable
- Corpus chunks: 641

| Mode | Hit@1 | Hit@3 | Hit@5 | MRR | Mean latency ms | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| vector | 0.6061 | 0.7879 | 0.7879 | 0.6950 | 1570.4 | 1538.6 | 1773.5 |
| hybrid | 0.4242 | 0.5455 | 0.6667 | 0.5206 | 1884.6 | 1825.8 | 2257.7 |
| keyword | 0.2727 | 0.5152 | 0.6061 | 0.4226 | 4571.5 | 1833.3 | 2319.0 |

### q006, q010, q014

| ID | Vector rank | Hybrid rank | Keyword rank |
|---|---:|---:|---:|
| q006 | 2 | 8 | 2 |
| q010 | miss | 10 | 9 |
| q014 | miss | miss | 2 |

### Full per-question first relevant rank (cap 2)

| ID | Answerable | Vector | Hybrid | Keyword |
|---|---:|---:|---:|---:|
| q001 | yes | 1 | 5 | 1 |
| q002 | yes | 1 | 1 | 1 |
| q003 | yes | 3 | 2 | 5 |
| q004 | yes | 3 | miss | miss |
| q005 | yes | 1 | 1 | 2 |
| q006 | yes | 2 | 8 | 2 |
| q007 | yes | miss | miss | miss |
| q008 | yes | 1 | miss | miss |
| q009 | yes | 2 | 9 | miss |
| q010 | yes | miss | 10 | 9 |
| q011 | yes | 1 | 9 | 5 |
| q012 | yes | 1 | 1 | 1 |
| q013 | yes | 8 | 4 | 6 |
| q014 | yes | miss | miss | 2 |
| q015 | yes | 6 | 5 | miss |
| q016 | yes | 2 | 1 | 2 |
| q017 | yes | 7 | miss | miss |
| q018 | yes | miss | miss | 10 |
| q019 | yes | 1 | 6 | 2 |
| q020 | yes | 1 | 1 | 3 |
| q021 | yes | 1 | 1 | 1 |
| q022 | yes | 1 | 2 | 1 |
| q023 | yes | 1 | 1 | 2 |
| q024 | yes | 1 | 1 | 1 |
| q025 | yes | 1 | 1 | 3 |
| q026 | yes | 1 | 1 | 1 |
| q027 | yes | 3 | 4 | 8 |
| q028 | yes | 1 | 1 | 1 |
| q029 | yes | 1 | 1 | 4 |
| q030 | yes | 1 | 3 | miss |
| q031 | yes | 1 | 3 | miss |
| q032 | yes | 1 | 1 | 8 |
| q033 | yes | 1 | 1 | 1 |
| q034 | no | miss | miss | miss |
| q035 | no | miss | miss | miss |
| q036 | no | miss | miss | miss |
| q037 | no | miss | miss | miss |
| q038 | no | miss | miss | miss |
| q039 | no | miss | miss | miss |
| q040 | no | miss | miss | miss |
| q041 | no | miss | miss | miss |
| q042 | no | miss | miss | miss |
| q043 | no | miss | miss | miss |
| q044 | no | miss | miss | miss |
| q045 | no | miss | miss | miss |

## Source cap: none

- Snapshot commit: `6e9a7035d1e127bf5d56657bcdd1006179b1e659`
- Questions: 45 total; 33 answerable
- Corpus chunks: 641

| Mode | Hit@1 | Hit@3 | Hit@5 | MRR | Mean latency ms | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| vector | 0.6061 | 0.7879 | 0.7879 | 0.6861 | 1280.1 | 1193.0 | 1552.1 |
| hybrid | 0.4242 | 0.5455 | 0.6061 | 0.5059 | 2096.4 | 2041.7 | 2487.2 |
| keyword | 0.2727 | 0.5152 | 0.6061 | 0.4109 | 2075.5 | 2030.7 | 2851.4 |

### q006, q010, q014

| ID | Vector rank | Hybrid rank | Keyword rank |
|---|---:|---:|---:|
| q006 | 2 | 8 | 2 |
| q010 | miss | miss | miss |
| q014 | miss | miss | 2 |

## Interpretation

Compare same-question flips in the JSON before selecting a default. Treat score gaps under roughly two answerable questions (2/33) as inconclusive; the source-path labels have known defects, so results indicate retrieval against this benchmark rather than answer quality.

**Decision:** retain vector as the default, with hybrid and keyword available for comparison. At cap 2, vector leads hybrid by six questions at Hit@1 and four at Hit@5, and leads keyword by eleven at Hit@1 and six at Hit@5. Those gaps exceed the brief’s rough 1–2 question noise band on this path-labeled benchmark; the q014 keyword win remains a useful targeted complement.
