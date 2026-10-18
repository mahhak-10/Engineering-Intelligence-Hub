"""Exploratory abstention threshold sweep over frozen evaluation outputs."""
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUTS = {
    "vector": ROOT / "evaluation/results/day8_v0.0.2/vector_v0.0.4_cap2.json",
    "hybrid": ROOT / "evaluation/results/day8_v0.0.2/hybrid_v0.0.1_cap2.json",
}
OUT = ROOT / "evaluation/results/day9_q014/abstention_calibration.json"


def metrics(rows, threshold):
    accepted = [r for r in rows if r["score"] >= threshold]
    tp = sum(r["answerable"] for r in accepted)
    fp = len(accepted) - tp
    positives = sum(r["answerable"] for r in rows)
    negatives = len(rows) - positives
    return {
        "threshold": round(threshold, 6),
        "accepted": len(accepted),
        "useful_answers": tp,
        "false_answers_on_unanswerable": fp,
        "answerable_coverage": round(tp / positives, 4) if positives else None,
        "unanswerable_false_answer_rate": round(fp / negatives, 4) if negatives else None,
        "precision_of_accepted": round(tp / len(accepted), 4) if accepted else None,
        "abstentions": len(rows) - len(accepted),
    }


def main():
    result = {"experiment": "day9-frozen45-abstention-threshold-sweep", "created_at_utc": datetime.now(timezone.utc).isoformat(), "threshold_field": "top1_score", "caveat": "Exploratory calibration on the same frozen 45 questions used for evaluation; not held-out validation and not enabled in production. Only 12 negatives, so thresholds are unstable.", "modes": {}}
    for mode, path in INPUTS.items():
        doc = json.loads(path.read_text(encoding="utf-8"))
        questions = doc["questions"]
        rows = [{"id": q["id"], "answerable": bool(q["answerable"]), "score": float(q["retrieved"][0]["similarity"])} for q in questions]
        scores = sorted({r["score"] for r in rows})
        thresholds = sorted({0.0, 1.000001, *scores, *( (a+b)/2 for a,b in zip(scores, scores[1:]) )})
        sweep = [metrics(rows, t) for t in thresholds]
        feasible = [m for m in sweep if m["unanswerable_false_answer_rate"] <= 0.10]
        selected = max(feasible, key=lambda m: (m["useful_answers"], -m["false_answers_on_unanswerable"])) if feasible else None
        result["modes"][mode] = {
            "source_report": str(path.relative_to(ROOT)),
            "question_count": len(rows),
            "answerable": sum(r["answerable"] for r in rows),
            "unanswerable": sum(not r["answerable"] for r in rows),
            "score_separation": {"answerable_mean": statistics.mean(r["score"] for r in rows if r["answerable"]), "unanswerable_mean": statistics.mean(r["score"] for r in rows if not r["answerable"])},
            "selected_operating_point_rule": "maximum useful answers subject to observed unanswerable false-answer rate <= 10%",
            "selected_operating_point": selected,
            "threshold_sweep": sweep,
        }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(OUT)
    for mode, data in result["modes"].items():
        print(mode, json.dumps(data["selected_operating_point"]))


if __name__ == "__main__":
    main()
