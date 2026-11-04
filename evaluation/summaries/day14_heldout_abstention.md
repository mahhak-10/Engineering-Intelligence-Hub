# Day 14 — held-out threshold evaluation

Run once with frozen Day 9 thresholds; no recalibration was performed. Snapshot commit: `36e456ff66f5a8589d00e41cb988cfc6a5d04985`. Held-out set: 30 questions, 20 answerable and 10 unanswerable; source paths were checked against the corpus.

| Mode | Frozen threshold | Answerable passed (20) | Answerable abstained | Unanswerable passed / false-answer opportunity (10) | Correctly abstained |
|---|---:|---:|---:|---:|---:|
| Vector | 0.779509 | 18 | 2 | 8 | 2 |
| Hybrid | 0.750467 | 19 | 1 | 7 | 3 |

These are threshold-pass counts, not verified useful generated answers. The model-signal and combined-signal metrics are unavailable because no LLM API key is configured. Mock tests cover model abstention and the threshold/model combination. Keep the feature flag off: the frozen thresholds admit many in-domain unanswerables, and 10 negatives leave substantial sampling uncertainty. Do not tune these thresholds on this held-out set.

Raw reports (including each score and retrieved paths): `evaluation/results/day14_abstention/heldout_abstention_vector.json` and `..._hybrid.json`.
