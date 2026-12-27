import json
from statistics import mean

import config
from models.schemas import AnalysisResult
from services.analysis import one_shot, workflow
from services.benchmark import get_cases
from services.errors import LLMError
from services.llm_client import LLMClient, Metrics
from services.structured_output import check_output, MODES


def get_fixtures():
    return json.loads((config.ROOT / "tests" / "invalid_outputs.json").read_text(encoding="utf-8"))


def validate_fixtures():
    results = []
    for fixture in get_fixtures():
        _, trace = check_output(fixture["raw"], AnalysisResult)
        results.append({**fixture, **trace, "matches_expected": trace["error_type"] == fixture["expected"]})
    return results


def run_stage(case, model, mode):
    metrics = Metrics()
    try:
        client = LLMClient(model, metrics, mode=mode, max_retries=2)
        result, _ = one_shot(client, case["paragraph"], case["base_law"])
        return {"success": True, "result": result.model_dump(), "metrics": metrics.as_dict()}
    except LLMError as exc:
        return {"success": False, "error": str(exc), "metrics": metrics.as_dict()}


def run_comparison_case(case, model):
    return {**case, **{mode: run_stage(case, model, mode) for mode in MODES}}


def summarize_mode(rows, mode):
    runs = [row[mode] for row in rows]
    if not runs:
        return {}
    def rate(key, final=False):
        return sum(
            bool(run["metrics"]["attempts"] and
                 run["metrics"]["attempts"][-1 if final else 0].get(key))
            for run in runs
        ) / len(runs)
    def avg(key):
        values = [run["metrics"][key] for run in runs]
        return round(mean(values), 4) if all(v is not None for v in values) else None
    return {
        "first_json_rate": rate("json_valid"),
        "first_pydantic_rate": rate("pydantic_valid"),
        "final_json_rate": rate("json_valid", final=True),
        "final_pydantic_rate": rate("pydantic_valid", final=True),
        "retries": sum(run["metrics"]["retries"] for run in runs),
        "seconds": avg("seconds"),
        "total_tokens": avg("total_tokens"),
    }


def make_structured_report(rows, model):
    return {
        "experiment": "structured_outputs",
        "model": model,
        "second_mode": "json_schema",
        "dataset_version": "complex_v2",
        "max_retries_per_stage": 2,
        "temperature": 0,
        "rows": rows,
        "summary": {mode: summarize_mode(rows, mode) for mode in MODES},
    }


SCENARIOS = ("normal", "repair_first", "exhaust_first", "exhaust_verification")


def injected_fault(scenario):
    if scenario not in SCENARIOS:
        raise ValueError("Неизвестный сценарий.")
    invalid = next(f["raw"] for f in get_fixtures() if f["id"] == "negative_count")
    def fault(stage, attempt, _raw):
        if (scenario == "repair_first" and stage == "analysis" and attempt == 1
            or scenario == "exhaust_first" and stage == "analysis"
            or scenario == "exhaust_verification" and stage == "verification"):
            return invalid
        return None
    return fault


def execute_demo(client, case, scenario):
    try:
        result, stages = workflow(client, case["paragraph"], case["base_law"])
        return {"scenario": scenario, "success": True, "result": result.model_dump(),
                "stages": stages, "metrics": client.metrics.as_dict(),
                "verification_status": stages[-1]["status"]}
    except LLMError as exc:
        return {"scenario": scenario, "success": False, "error": str(exc),
                "verification_status": "not_run", "metrics": client.metrics.as_dict()}


def run_demo(model, mode, scenario):
    client = LLMClient(model, Metrics(), mode=mode, max_retries=2, fault=injected_fault(scenario))
    result = execute_demo(client, get_cases()[1], scenario)
    return {**result, "model": model, "mode": mode, "simulated": False}


def simulated_demo(scenario):
    """Deterministic local demonstration; no provider call or paid usage."""
    case = get_cases()[1]
    client = LLMClient.__new__(LLMClient)
    client.model, client.metrics = "simulated", Metrics()
    client.mode, client.max_retries, client.fault = "prompt_only", 2, injected_fault(scenario)
    valid = json.dumps({
        "status": "contradiction", "contradictions": [{
            "base_law_article": "Статья 2", "base_law_fragment": "Плата за выдачу справки не взимается.",
            "new_law_fragment": "За выдачу справки взимается обязательная плата.", "explanation": "Противоположные требования к оплате первого экземпляра."
        }], "conclusion": "Выявлен конфликт требований.", "contradiction_count": 1,
        "needs_more_context": False, "missing_information": None
    }, ensure_ascii=False)
    def complete(messages, **_kwargs):
        client.metrics.calls += 1
        return valid
    client.complete = complete
    return {**execute_demo(client, case, scenario), "simulated": True}
