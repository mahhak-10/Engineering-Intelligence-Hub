"""Verify saved variant reports and compare them to the preserved baseline."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--checkout", type=Path, required=True)
    cli.add_argument("--plan", type=Path, required=True)
    cli.add_argument("--plan-sha256", required=True)
    cli.add_argument("--reports", type=Path, required=True)
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--probes", type=Path, required=True)
    args = cli.parse_args()

    # Use the approved builder and validators from the clean, planned checkout.
    root = args.checkout.resolve()
    sys.path.insert(0, str(root))
    from evaluation import frozen_variant_execution as variants
    from evaluation.review_isolated_baseline import review
    from evaluation.review_readonly_probes import compare, validate_rows

    if variants.PROJECT_ROOT.resolve() != root:
        cli.error("Review requires the planned checkout")
    plan = variants._read_object(args.plan, 256 * 1024)
    variants._require_plan_digest(plan, args.plan_sha256)
    role = plan["variant_instance_id"]
    local, _, publications, chunks = variants.build_inputs(
        root, plan["baseline_instance_id"], SimpleNamespace(instance_id=role, username="eih_publisher"),
        SimpleNamespace(instance_id=role, username="eih_reader"),
    )
    if plan != {**local, "destinations": plan["destinations"], "ddl_hooks": plan["ddl_hooks"]}:
        cli.error("Review plan differs from the committed builder inputs")
    receipt_path = args.reports / "publication.json"
    receipt = variants.read_json(receipt_path)
    if (
        receipt.get("plan_sha256") != args.plan_sha256 or receipt.get("instance_id") != role
        or receipt.get("independently_verified") != len(publications)
        or (receipt.get("status"), sorted(receipt.get("created", []))) not in (
            ("published", sorted(publications)), ("already_published", []),
        )
    ):
        cli.error("Saved independent publication verification does not match the plan")

    baseline, baseline_rows, _ = review(args.baseline, root)
    if (
        baseline["instance_id"] != plan["baseline_instance_id"]
        or baseline["git_commit"] != plan["baseline_git_commit"]
        or baseline["modes"][0]["report_sha256"] != plan["baseline_report_sha256"]
    ):
        cli.error("Preserved baseline differs from the approved plan")
    probes = compare(args.baseline, args.probes, root)
    if any(row["status"] != "verified" for row in probes["probes"]):
        cli.error("The seven controls must have verified reports")

    questions = variants.read_json(root / variants.QUESTIONS_PATH)
    controls = [{"configuration": {"mode": "vector", "top_k": 10, "source_cap": 2},
                 "metrics": probes["baseline"]["native"]}]
    controls.extend({"configuration": row["configuration"], "metrics": row["native"]}
                    for row in probes["probes"])
    results, missing = [], []
    for spec in plan["variants"]:
        report_path = args.reports / f"{spec['label']}.json"
        if not report_path.is_file():
            missing.append(spec["label"])
            continue
        raw = report_path.read_bytes()
        report = json.loads(raw)
        provenance = {"plan_sha256": args.plan_sha256, "instance_id": role, "variant": spec}
        rows = report["questions"]
        if len(rows) != len(questions) or any(report.get(key) != value for key, value in provenance.items()):
            cli.error(f"Variant report provenance or question count differs: {spec['label']}")
        depth = spec["retrieval"]["top_k"]
        validate_rows(rows, {"top_k": depth}, questions,
                      {chunk["chunk_id"]: chunk for chunk in chunks[spec["schema"]]})
        metrics = variants.at_depth(rows, depth)
        latency = variants.latency_summary([row["latency_ms"] for row in rows])
        if metrics != report["metrics"] or latency != report["latency_ms"]:
            cli.error(f"Variant metrics differ: {spec['label']}")
        results.append({
            "variant": spec, "report_sha256": hashlib.sha256(raw).hexdigest(), "question_count": len(rows),
            "metrics": metrics, "baseline_at_same_depth": variants.at_depth(baseline_rows, depth),
            "latency_ms": latency, "latency_scope": report.get("latency_scope", "includes_reader_verification"),
        })
    print(json.dumps({
        "plan_sha256": args.plan_sha256, "publication_receipt_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        "publication": receipt, "baseline_report_sha256": plan["baseline_report_sha256"],
        "controls": controls, "reports": results, "missing_reports": missing,
    }, indent=2))


if __name__ == "__main__":
    main()
