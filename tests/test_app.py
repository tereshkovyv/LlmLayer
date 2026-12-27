import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from xml.sax.saxutils import escape
from zipfile import ZipFile

from app import app
from models.schemas import AnalysisResult
from services.analysis import one_shot, workflow
from services.benchmark import get_cases, make_report, run_case
from services.errors import LLMError, InputError
from services.llm_client import LLMClient, Metrics
from services.docx_parser import extract_docx


def docx_bytes(*paragraphs, table_text=None):
    buffer = io.BytesIO()
    body = "".join(f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs)
    if table_text is not None:
        body += f"<w:tbl><w:tr><w:tc><w:p><w:r><w:t>{escape(table_text)}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    with ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>")
    return buffer.getvalue()

BASE = "Статья 1. Плата не взимается."
NEW = "Плата взимается."
FINAL = {"status": "contradiction", "conclusion": "Требования несовместимы.",
         "contradiction_count": 1, "needs_more_context": False, "missing_information": None,
         "contradictions": [{"base_law_article": "Статья 1", "base_law_fragment": "Плата не взимается.",
                             "new_law_fragment": "Плата взимается.", "explanation": "Противоположные требования."}]}
class AnalysisTests(unittest.TestCase):
    def test_one_shot_one_call(self):
        client = MagicMock()
        client.structured.return_value = AnalysisResult.model_validate(FINAL)
        result, stages = one_shot(client, NEW, BASE)
        self.assertEqual(result.status, "contradiction")
        self.assertEqual(client.structured.call_count, 1)
        self.assertEqual(stages, [])

    def test_workflow_two_calls_and_transfer(self):
        client = MagicMock()
        preliminary = AnalysisResult.model_validate(FINAL)
        verified = AnalysisResult(status="no_contradiction", contradictions=[], conclusion="Уточнённый вывод",
                                  contradiction_count=0, needs_more_context=False, missing_information=None)
        client.structured.side_effect = [preliminary, verified]
        result, stages = workflow(client, NEW, BASE)
        self.assertEqual(client.structured.call_count, 2)
        first_call, second_call = client.structured.call_args_list
        self.assertEqual(first_call.args[1], {"new_paragraph": NEW, "base_law": BASE})
        self.assertEqual(second_call.args[1]["preliminary_result"], preliminary.model_dump())
        self.assertEqual(second_call.args[1]["base_law"], BASE)
        self.assertEqual(result.status, "no_contradiction")
        self.assertEqual(len(stages), 2)
        self.assertEqual(stages[-1]["status"], "verified")
        self.assertTrue(stages[-1]["data"]["status_changed"])

    def test_workflow_fallback_on_verification_error(self):
        preliminary = AnalysisResult.model_validate(FINAL)
        client = MagicMock()
        client.structured.side_effect = [preliminary, LLMError("Некорректный JSON")]
        result, stages = workflow(client, NEW, BASE)
        self.assertEqual(result, preliminary)
        self.assertEqual(client.structured.call_count, 2)
        self.assertEqual(stages[-1]["status"], "fallback")
        self.assertIn("Некорректный JSON", stages[-1]["data"]["error"])

    def test_workflow_fallback_on_invalid_verified_citation(self):
        preliminary = AnalysisResult.model_validate(FINAL)
        verified = AnalysisResult.model_validate(FINAL)
        verified.contradictions[0].base_law_fragment = "Несуществующая цитата"
        client = MagicMock()
        client.structured.side_effect = [preliminary, verified]
        result, stages = workflow(client, NEW, BASE)
        self.assertEqual(result, preliminary)
        self.assertEqual(stages[-1]["status"], "fallback")

    def test_reject_invented_citation(self):
        client = MagicMock()
        result = AnalysisResult.model_validate(FINAL)
        result.contradictions[0].base_law_fragment = "Несуществующая цитата"
        client.structured.return_value = result
        with self.assertRaises(LLMError):
            one_shot(client, NEW, BASE)

    def test_invalid_json(self):
        client = LLMClient.__new__(LLMClient)
        client.mode, client.max_retries, client.fault = "prompt_only", 0, None
        client.metrics = Metrics()
        client.complete = MagicMock(return_value="not json")
        with self.assertRaises(LLMError):
            client.structured("prompt", {}, AnalysisResult)

    def test_failed_first_stage_stops_workflow(self):
        client = MagicMock()
        client.structured.side_effect = LLMError("test")
        with self.assertRaises(LLMError):
            workflow(client, NEW, BASE)
        self.assertEqual(client.structured.call_count, 1)

    def test_metrics_missing_usage(self):
        metrics = Metrics()
        metrics.calls = 2
        metrics.usages = [{"total_tokens": 10}]
        self.assertIsNone(metrics.as_dict()["total_tokens"])

    def test_empty_length_response_reports_limit(self):
        client = LLMClient.__new__(LLMClient)
        client.model = "test/model"
        client.metrics = Metrics()
        usage = MagicMock()
        usage.model_dump.return_value = {"prompt_tokens": 1000, "completion_tokens": 8192}
        response = SimpleNamespace(usage=usage, choices=[
            SimpleNamespace(finish_reason="length", message=SimpleNamespace(content=None))
        ])
        with self.assertRaisesRegex(LLMError, "Достигнут лимит"):
            client.response_text(response, 3000)

    def test_empty_stop_response_reports_diagnostic(self):
        client = LLMClient.__new__(LLMClient)
        client.model = "test/model"
        client.metrics = Metrics()
        response = SimpleNamespace(usage=None, choices=[
            SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="  "))
        ])
        with self.assertRaisesRegex(LLMError, "finish_reason: stop"):
            client.response_text(response, 12345)

    def test_nonempty_response(self):
        client = LLMClient.__new__(LLMClient)
        client.model = "test/model"
        client.metrics = Metrics()
        response = SimpleNamespace(usage=None, choices=[
            SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="Ответ"))
        ])
        self.assertEqual(client.response_text(response, 100), "Ответ")

class RouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_pages(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(len(self.client.get("/api/benchmark/cases").json["cases"]), 10)


    def test_bad_input(self):
        self.assertEqual(self.client.post("/api/chat", json={"messages": []}).status_code, 400)
        self.assertEqual(self.client.post("/api/one-shot", data={}).status_code, 400)

    @patch("routes.api.LLMClient")
    def test_chat(self, client):
        client.return_value.complete.return_value = "Ответ"
        response = self.client.post("/api/chat", json={"model": "test/model",
            "messages": [{"role": "user", "content": "Привет"}]})
        self.assertEqual(response.json["answer"], "Ответ")

    @patch("routes.api.LLMClient")
    def test_analysis_routes(self, client):
        for endpoint in ("one-shot", "workflow"):
            result = AnalysisResult.model_validate(FINAL)
            client.return_value.structured.side_effect = ([result] if endpoint == "one-shot"
                else [result, result])
            response = self.client.post("/api/" + endpoint, data={
                "paragraph": NEW, "model": "test/model",
                "docx": (io.BytesIO(docx_bytes(BASE)), "law.docx")})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["result"]["status"], "contradiction")
            if endpoint == "workflow":
                self.assertEqual(response.json["stages"][-1]["status"], "verified")

    @patch("services.benchmark.LLMClient")
    def test_benchmark_records_verification_fallback(self, client):
        case = get_cases()[1]
        preliminary = AnalysisResult(status="no_contradiction", contradictions=[], conclusion="Предварительный ответ",
                                     contradiction_count=0, needs_more_context=False, missing_information=None)
        client.return_value.structured.side_effect = [preliminary, LLMError("Ошибка проверки")]
        run = run_case(case, "workflow", "test/model")
        self.assertTrue(run["success"])
        self.assertEqual(run["verification_status"], "fallback")
        self.assertEqual(run["result"], preliminary.model_dump())

    def test_benchmark_summary_and_save(self):
        rows = []
        for case in get_cases():
            def run(calls):
                return {"success": True, "result": {"status": case["expected"]},
                        "metrics": {"calls": calls, "seconds": 1, "total_tokens": 50, "cost": None}}
            workflow_run = run(2)
            workflow_run["verification_status"] = "fallback" if case["id"] == "C01" else "verified"
            rows.append({**case, "one_shot": run(1), "workflow": workflow_run})
        report = make_report(rows, "test/model")
        self.assertEqual(report["summary"]["one_shot"]["accuracy"], 1)
        self.assertEqual(report["summary"]["workflow"]["calls"], 2)
        self.assertEqual(set(report["summary"]["workflow"]), {
            "success_rate", "accuracy", "seconds", "calls", "total_tokens", "cost"
        })
        self.assertEqual(report["differences"], [])
        with tempfile.TemporaryDirectory() as tmp, patch("config.RESULTS_DIR", Path(tmp)):
            response = self.client.post("/api/benchmark/report", json={"model": "test/model", "rows": rows})
            self.assertEqual(response.status_code, 200)
            self.assertTrue((Path(tmp) / response.json["filename"]).is_file())

class DOCXTests(unittest.TestCase):
    def test_docx_text_and_table(self):
        from werkzeug.datastructures import FileStorage
        data = docx_bytes("Статья 1.", "Текст нормы", table_text="Текст таблицы")
        self.assertEqual(extract_docx(FileStorage(io.BytesIO(data), filename="law.docx"), 1000),
                         "Статья 1.\nТекст нормы\nТекст таблицы")

    def test_docx_limit(self):
        from werkzeug.datastructures import FileStorage
        data = docx_bytes("12345", "67890")
        self.assertEqual(extract_docx(FileStorage(io.BytesIO(data), filename="law.docx"), 11),
                         "12345\n67890")
        with self.assertRaises(InputError):
            extract_docx(FileStorage(io.BytesIO(data), filename="law.docx"), 10)

    def test_invalid_or_empty_docx(self):
        from werkzeug.datastructures import FileStorage
        for data, filename in [(b"invalid", "law.docx"), (docx_bytes(), "empty.docx"),
                               (docx_bytes("text"), "law.pdf")]:
            with self.subTest(filename=filename), self.assertRaises(InputError):
                extract_docx(FileStorage(io.BytesIO(data), filename=filename), 1000)

if __name__ == "__main__":
    unittest.main()

