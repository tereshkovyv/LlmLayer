import asyncio
import importlib.util
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app import app
from services.document_store import connection, document, split_articles
from services.document_tools import execute, tool_schemas
from services.tool_benchmark import fixture, check_trace, security_checks
from services.tool_calling import run_tools
from services.tool_transport import transport
from tests.test_app import docx_bytes, FINAL, NEW
from models.schemas import AnalysisResult


def response(name=None, args=None, answer=None):
    calls = [] if name is None else [SimpleNamespace(
        id=name, function=SimpleNamespace(name=name, arguments=json.dumps(args)))]
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason="tool_calls" if calls else "stop",
        message=SimpleNamespace(tool_calls=calls, content=answer))])


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "database.sqlite3"
        fixture(self.path)

    def test_parser(self):
        parts = split_articles("Преамбула\nСтатья 1.1. Название\nТекст\nСтатья 2. Другая\nТекст")
        self.assertEqual([p[0] for p in parts], ["", "1.1", "2"])
        self.assertEqual(len(split_articles("x" * 17000)), 3)

    def test_database_and_tools(self):
        self.assertEqual(execute("find_documents", {"query": "ХРАНЕНИЯ"}, self.path)["documents"][0]["id"], 2)
        articles = execute("search_articles", {"document_id": 1, "query": "УВЕДОМЛЕНИЕ"}, self.path)
        self.assertEqual(articles["articles"][0]["article_id"], 2)
        self.assertIn("36", execute("get_article", {"document_id": 1, "article_id": 2}, self.path)["text"])
        self.assertFalse(execute("get_article", {"document_id": 2, "article_id": 2}, self.path)["ok"])
        with connection(self.path) as db, self.assertRaises(sqlite3.OperationalError):
            db.execute("DELETE FROM documents")
        self.assertEqual(document(1, self.path)["title"], "Регламент доступа")

    def test_validation(self):
        for name, args in [
            ("execute_sql", {"sql": "DELETE FROM documents"}),
            ("get_article", {"document_id": "1", "article_id": 1}),
            ("search_articles", {"document_id": 1, "query": "x", "limit": 100}),
            ("find_documents", {"query": "", "sql": "SELECT 1"}),
            ("get_article", {"document_id": 999, "article_id": 1}),
        ]:
            self.assertFalse(execute(name, args, self.path)["ok"])
        self.assertEqual(execute("find_documents", {"query": "' OR 1=1 --"}, self.path)["documents"], [])

    def test_sequential_calls(self):
        client = MagicMock()
        captured = []
        replies = iter([
            response("find_documents", {"query": "доступа"}),
            response("search_articles", {"document_id": 1, "query": "уведомление"}),
            response("get_article", {"document_id": 1, "article_id": 2}),
            response(answer="Уведомление за 36 часов.")
        ])
        def complete(**kwargs):
            captured.append(list(kwargs["messages"]))
            return next(replies)
        client.chat.completions.create.side_effect = complete
        result = asyncio.run(run_tools("Найди срок", "test", "direct", self.path, client=client))
        self.assertTrue(result["success"])
        self.assertEqual(result["metrics"]["calls"], 3)
        self.assertTrue(check_trace(result["trace"], [
            ("find_documents", 1), ("search_articles", 2), ("get_article", 2)]))
        self.assertEqual(captured[1][-1]["role"], "tool")
        self.assertEqual(captured[1][-1]["tool_call_id"], "find_documents")

    def test_bad_arguments_followed_by_recovery(self):
        client = MagicMock()
        bad = response("get_article", {"document_id": "1", "article_id": 2})
        malformed = response("find_documents", {})
        malformed.choices[0].message.tool_calls[0].function.arguments = "{"
        client.chat.completions.create.side_effect = [
            malformed, bad, response("get_article", {"document_id": 1, "article_id": 2}),
            response(answer="36 часов")]
        run = asyncio.run(run_tools("Найди срок", "test", "direct", self.path, client=client))
        self.assertTrue(run["success"])
        self.assertEqual(run["metrics"]["errors"], 2)
        self.assertEqual([item["result"]["ok"] for item in run["trace"]], [False, False, True])

    def test_call_limit(self):
        client = MagicMock()
        client.chat.completions.create.return_value = response("find_documents", {"query": ""})
        run = asyncio.run(run_tools("Найди всё", "test", "direct", self.path, client=client))
        self.assertFalse(run["success"])
        self.assertEqual(run["metrics"]["calls"], 6)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "MCP SDK not installed")
    def test_mcp_real_subprocess(self):
        async def exercise():
            async with transport("mcp", self.path) as backend:
                self.assertEqual(backend.schemas, tool_schemas())
                for name, args in [("find_documents", {"query": ""}),
                                   ("search_articles", {"document_id": 1, "query": "2"}),
                                   ("get_article", {"document_id": 1, "article_id": 2})]:
                    self.assertEqual(await backend.call(name, args), execute(name, args, self.path))
            self.assertTrue(all(row["blocked"] for row in await security_checks()))
        asyncio.run(exercise())

    def test_upload_and_select(self):
        with patch("config.DATABASE_PATH", self.path):
            client = app.test_client()
            upload = client.post("/api/documents", data={"title": "Новый закон",
                "docx": (io.BytesIO(docx_bytes("Статья 1. Плата не взимается.")), "law.docx")})
            self.assertEqual(upload.status_code, 201)
            new_id = upload.json["id"]
            self.assertEqual(len(client.get("/api/documents").json["documents"]), 3)
            self.assertEqual(client.get(f"/api/documents/{new_id}").json["document"]["title"], "Новый закон")
            with patch("routes.api.LLMClient") as llm:
                llm.return_value.structured.return_value = AnalysisResult.model_validate(FINAL)
                result = client.post("/api/one-shot", data={"document_id": new_id,
                    "paragraph": NEW, "model": "test/model"})
                self.assertEqual(result.status_code, 200)
