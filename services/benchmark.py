import json
from datetime import datetime, timezone
from statistics import mean
from uuid import uuid4
import config
from services.analysis import one_shot, workflow
from services.errors import LLMError
from services.llm_client import LLMClient, Metrics

METHODS = {"one_shot": one_shot, "workflow": workflow}

def get_cases():
    return json.loads((config.ROOT / "tests" / "cases.json").read_text(encoding="utf-8"))

def run_case(case, method, model):
    metrics = Metrics()
    try:
        client = LLMClient(model, metrics)
        result, stages = METHODS[method](client, case["paragraph"], case["base_law"])
        run = {"success": True, "result": result.model_dump(), "metrics": metrics.as_dict()}
        if method == "workflow":
            run["stages"] = stages
            run["verification_status"] = stages[-1]["status"]
        return run
    except LLMError as exc:
        run = {"success": False, "error": str(exc), "metrics": metrics.as_dict()}
        if method == "workflow":
            run["verification_status"] = "not_run"
        return run

def summarize(rows, method):
    runs = [row[method] for row in rows]
    if not runs:
        return {}
    correct = sum(run["success"] and run["result"]["status"] == row["expected"]
                  for row, run in zip(rows, runs))
    # Macro F1 across the three explicitly defined classes. Failed runs count as misses.
    scores = []
    for label in ("contradiction", "no_contradiction", "insufficient_information"):
        tp = fp = fn = 0
        for row, run in zip(rows, runs):
            prediction = run["result"]["status"] if run["success"] else None
            tp += prediction == label and row["expected"] == label
            fp += prediction == label and row["expected"] != label
            fn += prediction != label and row["expected"] == label
        if 2 * tp + fp + fn:
            scores.append(2 * tp / (2 * tp + fp + fn))
    def avg(key):
        values = [run["metrics"][key] for run in runs]
        return round(mean(values), 4) if all(v is not None for v in values) else None
    reviewed = [run["explanation_score"] for run in runs if run.get("explanation_score") is not None]
    summary = {
        "success_rate": sum(run["success"] for run in runs) / len(runs),
        "accuracy": correct / len(runs),
        "macro_f1": mean(scores) if scores else 0,
        "seconds": avg("seconds"), "calls": avg("calls"),
        "total_tokens": avg("total_tokens"), "cost": avg("cost"),
        "explanation_score": mean(reviewed) if reviewed else None,
    }
    if method == "workflow" and all("verification_status" in run for run in runs):
        summary["verification_rate"] = sum(
            run["verification_status"] == "verified" for run in runs
        ) / len(runs)
        summary["fallback_count"] = sum(run["verification_status"] == "fallback" for run in runs)
    return summary

def make_report(rows, model):
    return {"model": model, "workflow_variant": "analysis_and_verification", "rows": rows,
            "summary": {method: summarize(rows, method) for method in METHODS},
            "differences": [row["id"] for row in rows
                            if row["one_shot"].get("result", {}).get("status")
                            != row["workflow"].get("result", {}).get("status")]}

def save_report(report):
    config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8] + ".json"
    (config.RESULTS_DIR / name).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return name

def run_benchmark(model):
    rows = []
    for case in get_cases():
        rows.append({**case, **{method: run_case(case, method, model) for method in METHODS}})
    report = make_report(rows, model)
    save_report(report)
    return report

