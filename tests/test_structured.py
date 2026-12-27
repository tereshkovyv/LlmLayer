import json
import unittest
from unittest.mock import MagicMock, patch

from app import app
from models.schemas import AnalysisResult
from services.analysis import one_shot
from services.benchmark import get_cases
from services.errors import LLMError
from services.llm_client import LLMClient, Metrics
from services.structured_benchmark import (
    validate_fixtures, simulated_demo, summarize_mode, make_structured_report,
)
from services.structured_output import MODES, response_format, check_output


VALID = {"status": "no_contradiction", "contradictions": [], "conclusion": "Совместимые нормы.",
         "contradiction_count": 0, "needs_more_context": False, "missing_information": None}


def fake_client(mode="prompt_only", responses=(), max_retries=2):
    client = LLMClient.__new__(LLMClient)
    client.model, client.metrics = "test/model", Metrics()
    client.mode, client.max_retries, client.fault = mode, max_retries, None
    client.complete = MagicMock(side_effect=responses)
    return client


class StructuredTests(unittest.TestCase):
    def test_schema(self):
        schema = AnalysisResult.model_json_schema()
        self.assertEqual(len(schema["required"]), 6)
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["contradiction_count"]["minimum"], 0)
        self.assertIn({"type": "null"}, schema["properties"]["missing_information"]["anyOf"])

    def test_fixture_errors(self):
        fixtures = validate_fixtures()
        self.assertTrue(all(f["matches_expected"] for f in fixtures))
        self.assertGreaterEqual(sum(f["error_type"] == "pydantic" for f in fixtures), 3)

    def test_native_response_format(self):
        self.assertEqual(MODES, ("prompt_only", "json_schema"))
        client = fake_client("json_schema", [json.dumps(VALID)])
        self.assertEqual(client.structured("prompt", {}, AnalysisResult).status, "no_contradiction")
        kwargs = client.complete.call_args.kwargs
        self.assertEqual(kwargs["response_format"]["type"], "json_schema")
        self.assertTrue(kwargs["response_format"]["json_schema"]["strict"])
        self.assertEqual(kwargs["response_format"]["json_schema"]["schema"], AnalysisResult.model_json_schema())
        self.assertNotIn("JSON Schema:", client.complete.call_args.args[0][0]["content"])
        self.assertIsNone(response_format("prompt_only", AnalysisResult))
        with self.assertRaises(ValueError):
            response_format("unsupported", AnalysisResult)

    def test_prompt_only_retries_with_feedback(self):
        client = fake_client(responses=[json.dumps({**VALID, "contradiction_count": 3}), json.dumps(VALID)])
        self.assertEqual(client.structured("prompt", {}, AnalysisResult).contradiction_count, 0)
        self.assertIsNone(client.complete.call_args.kwargs["response_format"])
        self.assertIn("contradiction_count", client.complete.call_args.args[0][-1]["content"])
        self.assertEqual(client.metrics.as_dict()["retries"], 1)
        self.assertTrue(client.metrics.attempts[0]["json_valid"])
        self.assertFalse(client.metrics.attempts[0]["pydantic_valid"])
        self.assertTrue(client.metrics.attempts[1]["business_valid"])

    def test_retry_limit(self):
        client = fake_client(responses=["bad json"] * 3)
        with self.assertRaisesRegex(LLMError, "3 попыток"):
            client.structured("prompt", {}, AnalysisResult)
        self.assertEqual(client.complete.call_count, 3)
        self.assertEqual(client.metrics.as_dict()["retries"], 2)

    def test_api_error_does_not_retry_or_switch_mode(self):
        client = fake_client("json_schema", [LLMError("unsupported schema")])
        with self.assertRaises(LLMError):
            client.structured("prompt", {}, AnalysisResult)
        self.assertEqual(client.complete.call_count, 1)
        self.assertEqual(client.metrics.attempts[0]["error_type"], "api")
        self.assertEqual(client.mode, "json_schema")

    def test_pydantic_cross_field_rules(self):
        for sample in ({**VALID, "needs_more_context": True},
                       {**VALID, "missing_information": "Не указано"},
                       {**VALID, "contradiction_count": "0"}):
            result, record = check_output(json.dumps(sample), AnalysisResult)
            self.assertIsNone(result)
            self.assertEqual(record["error_type"], "pydantic")

    def test_business_validation_is_retried(self):
        case = get_cases()[1]
        bad = {**VALID, "status": "contradiction", "contradiction_count": 1,
               "contradictions": [{"base_law_article": "Статья 2", "base_law_fragment": "Нет такой цитаты",
                                   "new_law_fragment": case["paragraph"], "explanation": "Ошибка"}]}
        fixed = {**bad, "contradictions": [{**bad["contradictions"][0],
                                          "base_law_fragment": "Плата за выдачу справки не взимается."}]}
        client = fake_client(responses=[json.dumps(bad), json.dumps(fixed)])
        result, _ = one_shot(client, case["paragraph"], case["base_law"])
        self.assertEqual(result.status, "contradiction")
        self.assertEqual(client.metrics.attempts[0]["error_type"], "business")
        self.assertTrue(client.metrics.attempts[1]["business_valid"])

    def test_controlled_workflow_scenarios(self):
        repaired = simulated_demo("repair_first")
        self.assertTrue(repaired["success"])
        self.assertEqual(repaired["metrics"]["calls"], 3)
        self.assertTrue(repaired["metrics"]["attempts"][0]["injected"])
        exhausted = simulated_demo("exhaust_first")
        self.assertFalse(exhausted["success"])
        self.assertEqual(exhausted["metrics"]["calls"], 3)
        self.assertTrue(all(a["stage"] == "analysis" for a in exhausted["metrics"]["attempts"]))
        fallback = simulated_demo("exhaust_verification")
        self.assertTrue(fallback["success"])
        self.assertEqual(fallback["verification_status"], "fallback")
        self.assertEqual(fallback["metrics"]["calls"], 4)

    def test_experiment_summary(self):
        trace = [{"json_valid": True, "pydantic_valid": False, "business_valid": False},
                 {"json_valid": True, "pydantic_valid": True, "business_valid": True}]
        run = {"success": True, "result": VALID, "metrics": {"attempts": trace, "retries": 1,
               "seconds": 2, "total_tokens": 100, "calls": 2}}
        row = {"expected": "no_contradiction", "prompt_only": run, "json_schema": run}
        report = make_structured_report([row], "test/model")
        s = report["summary"]["prompt_only"]
        self.assertEqual(s["first_pydantic_rate"], 0)
        self.assertEqual(s["final_pydantic_rate"], 1)
        self.assertEqual(s["retries"], 1)
        self.assertEqual(set(s), {
            "first_json_rate", "first_pydantic_rate", "final_json_rate",
            "final_pydantic_rate", "retries", "seconds", "total_tokens",
        })

    def test_demo_route_offline(self):
        http = app.test_client()
        self.assertEqual(http.get("/api/structured/fixtures").status_code, 200)
        response = http.post("/api/structured/demo", json={"simulated": True, "scenario": "repair_first"})
        self.assertTrue(response.json["success"])
        self.assertTrue(response.json["simulated"])


if __name__ == "__main__":
    unittest.main()
