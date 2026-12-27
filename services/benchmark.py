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
        client = LLMClient(model, metrics, mode="prompt_only", max_retries=0)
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
    def avg(key):
        values = [run["metrics"][key] for run in runs]
        return round(mean(values), 4) if all(v is not None for v in values) else None
    return {
        "success_rate": sum(run["success"] for run in runs) / len(runs),
        "accuracy": correct / len(runs),
        "seconds": avg("seconds"), "calls": avg("calls"),
        "total_tokens": avg("total_tokens"), "cost": avg("cost"),
    }

def make_report(rows, model):
    return {"model": model, "workflow_variant": "analysis_and_verification", "dataset_version": "complex_v2", "rows": rows,
            "summary": {method: summarize(rows, method) for method in METHODS},
            "differences": [row["id"] for row in rows
                            if row["one_shot"].get("result", {}).get("status")
                            != row["workflow"].get("result", {}).get("status")]}

def save_report(report):
    config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8] + ".json"
    (config.RESULTS_DIR / name).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return name


