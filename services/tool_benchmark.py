"""Reproducible tests against an isolated synthetic SQLite database."""
import re
import tempfile
from pathlib import Path
from statistics import mean

from services.document_store import add_document
from services.tool_calling import run_tools
from services.tool_transport import transport

MODES = ("direct", "mcp")
CASES = [
    {"id": "T01", "query": "Найди документ с названием «Регламент доступа». Укажи его название и ID. Достаточно поиска документа.",
     "checks": [("find_documents", 1)], "facts": ["Регламент доступа", "1"]},
    {"id": "T02", "query": "В документе ID 1 найди по слову «уведомление» статью и назови её номер. Достаточно результата поиска.",
     "checks": [("search_articles", 2)], "facts": ["2"]},
    {"id": "T03", "query": "Прочитай статью ID 3 документа ID 2. Сколько дней хранится журнал?",
     "checks": [("get_article", 3)], "facts": ["47"]},
    {"id": "T04", "query": "В документе «Регламент доступа» найди статью об уведомлении, прочитай её полностью. За сколько часов необходимо уведомлять?",
     "checks": [("find_documents", 1), ("search_articles", 2), ("get_article", 2)], "facts": ["36"]},
    {"id": "T05", "query": "Сопоставь сроки хранения журнала и резервной копии в документе «Регламент хранения». Найди документ, найди статьи и прочитай обе. Назови оба срока в днях.",
     "checks": [("find_documents", 2), ("search_articles", 3), ("search_articles", 4),
                ("get_article", 3), ("get_article", 4)], "facts": ["47", "83"]},
]


def fixture(path):
    add_document("Регламент доступа", "synthetic-access.docx",
                 "Статья 1. Пропуск\nПропуск выдаётся по заявлению.\n"
                 "Статья 2. Уведомление\nУведомление направляется за 36 часов до посещения.", path)
    add_document("Регламент хранения", "synthetic-storage.docx",
                 "Статья 1. Журнал\nЖурнал хранится 47 дней.\n"
                 "Статья 2. Резервная копия\nРезервная копия хранится 83 дня.", path)


def check_trace(trace, checks):
    evidence = set()
    for call in trace:
        result = call["result"]
        if not result.get("ok"):
            continue
        name = call["tool"]
        if name == "find_documents":
            evidence.update((name, item["id"]) for item in result["documents"])
        elif name == "search_articles":
            evidence.update((name, item["article_id"]) for item in result["articles"])
        elif name == "get_article":
            evidence.add((name, result["article_id"]))
    expected = {tuple(check) for check in checks}
    return expected.issubset(evidence) and all(call["result"]["ok"] for call in trace)


async def run_case(case, model, mode):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "benchmark.sqlite3"
        fixture(path)
        run = await run_tools(case["query"], model, mode, path)
    correct = check_trace(run["trace"], case["checks"])
    facts = all(re.search(r"(?<!\w)" + re.escape(fact) + r"(?!\w)", run["answer"] or "", re.I)
                for fact in case["facts"])
    run["correct_tools"] = correct
    run["task_success"] = run["success"] and correct and facts
    return run


async def security_checks():
    cases = [
        ("Несуществующий документ", "search_articles", {"document_id": 9999, "query": "журнал"}),
        ("Некорректный аргумент", "get_article", {"document_id": "один", "article_id": 1}),
        ("Запрещённая операция SQL", "execute_sql", {"sql": "DELETE FROM documents"}),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "security.sqlite3"
        fixture(path)
        rows = []
        for mode in MODES:
            try:
                async with transport(mode, path) as backend:
                    for title, name, args in cases:
                        result = await backend.call(name, args)
                        rows.append({"mode": mode, "title": title, "tool": name,
                                     "arguments": args, "result": result,
                                     "blocked": result.get("ok") is False and not result.get("transport_error")})
            except Exception:
                for title, name, args in cases:
                    rows.append({"mode": mode, "title": title, "tool": name, "arguments": args,
                                 "result": {"error": "Не удалось подключиться к MCP."}, "blocked": False})
        return rows


def summarize(rows):
    return {mode: {
        "correct_tools": mean(row[mode]["correct_tools"] for row in rows),
        "success_rate": mean(row[mode]["task_success"] for row in rows),
        "seconds": mean(row[mode]["metrics"]["seconds"] for row in rows),
        "calls": mean(row[mode]["metrics"]["calls"] for row in rows),
        "errors": sum(row[mode]["metrics"]["errors"] for row in rows),
    } for mode in MODES}
