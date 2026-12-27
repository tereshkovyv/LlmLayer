from flask import Blueprint, jsonify, request
import asyncio
from services import document_store
from services.tool_calling import run_tools
from services import tool_benchmark
import config
from services.analysis import one_shot, workflow
from services.benchmark import get_cases, run_case, make_report, save_report, METHODS
from services.errors import InputError, LLMError
from services.llm_client import LLMClient, Metrics
from services.docx_parser import extract_docx
from services.structured_output import MODES
from services.structured_benchmark import (
    run_comparison_case, make_structured_report,
    validate_fixtures, run_demo, simulated_demo, SCENARIOS,
)

api = Blueprint("api", __name__)

def model_id(data):
    model = data.get("model", config.MODEL)
    if not isinstance(model, str) or not model.strip() or len(model) > 200:
        raise InputError("Укажите идентификатор модели.")
    return model.strip()

def json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise InputError("Ожидается JSON-объект.")
    return data

def generation_mode(data):
    mode = data.get("mode", "prompt_only")
    if mode not in MODES:
        raise InputError("Неизвестный режим генерации.")
    return mode

@api.errorhandler(InputError)
def input_error(exc):
    return jsonify(error=str(exc)), 400

@api.errorhandler(LLMError)
def model_error(exc):
    return jsonify(error=str(exc)), 502

@api.get("/health")
def health():
    return jsonify(status="ok", configured=bool(config.API_KEY))

@api.post("/chat")
def chat():
    data = json_body()
    messages = data.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > 50:
        raise InputError("Передайте от 1 до 50 сообщений.")
    for item in messages:
        if not isinstance(item, dict) or item.get("role") not in ("user", "assistant") or not isinstance(item.get("content"), str) or not item["content"].strip():
            raise InputError("Некорректное сообщение.")
    if messages[-1]["role"] != "user" or sum(len(m["content"]) for m in messages) > 60_000:
        raise InputError("Некорректная или слишком длинная история чата.")
    metrics = Metrics()
    text = LLMClient(model_id(data), metrics).complete(
        [{"role": m["role"], "content": m["content"]} for m in messages])
    return jsonify(answer=text, metrics=metrics.as_dict())

def analyze(method):
    paragraph = request.form.get("paragraph", "").strip()
    if not paragraph or len(paragraph) > config.MAX_PARAGRAPH_CHARS:
        raise InputError("Введите абзац до 12 000 символов.")
    model = model_id(request.form)
    saved_id = request.form.get("document_id", "").strip()
    if saved_id:
        base_law = document_store.document(parse_document_id(saved_id))["text"]
    else:
        base_law = extract_docx(request.files.get("docx"), config.MAX_DOCUMENT_CHARS)
    metrics = Metrics()
    try:
        result, stages = method(LLMClient(model, metrics, mode=generation_mode(request.form)), paragraph, base_law)
    except LLMError as exc:
        return jsonify(error=str(exc), metrics=metrics.as_dict()), 502
    return jsonify(result=result.model_dump(), stages=stages, metrics=metrics.as_dict())

@api.post("/one-shot")
def analyze_one_shot():
    return analyze(one_shot)

@api.post("/workflow")
def analyze_workflow():
    return analyze(workflow)

@api.get("/benchmark/cases")
def benchmark_cases():
    return jsonify(cases=get_cases())

@api.post("/benchmark/case")
def benchmark_case():
    data = json_body()
    model = model_id(data)
    if not config.API_KEY:
        raise InputError("Не задан ROUTERAI_API_KEY в .env.")
    case = next((c for c in get_cases() if c["id"] == data.get("case_id")), None)
    if case is None:
        raise InputError("Неизвестный тестовый пример.")
    return jsonify({**case, **{method: run_case(case, method, model) for method in METHODS}})

@api.post("/benchmark/report")
def benchmark_report():
    data = json_body()
    model = model_id(data)
    rows = data.get("rows")
    cases = get_cases()
    if not isinstance(rows, list) or len(rows) != len(cases):
        raise InputError("Для отчёта нужны результаты всех тестов.")
    # Only local benchmark data is accepted; expected labels are restored from fixtures.
    try:
        by_id = {row["id"]: row for row in rows}
        clean = []
        for case in cases:
            row = by_id[case["id"]]
            clean.append({**case, **{method: row[method] for method in METHODS}})
        report = make_report(clean, model)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise InputError("Некорректные данные отчёта.") from exc
    return jsonify(report=report, filename=save_report(report))

@api.get("/structured/fixtures")
def structured_fixtures():
    return jsonify(fixtures=validate_fixtures())

@api.post("/structured/case")
def structured_case():
    data = json_body()
    if not config.API_KEY:
        raise InputError("Не задан ROUTERAI_API_KEY в .env.")
    model = model_id(data)
    case = next((c for c in get_cases() if c["id"] == data.get("case_id")), None)
    if case is None:
        raise InputError("Неизвестный тестовый пример.")
    return jsonify(run_comparison_case(case, model))

@api.post("/structured/report")
def structured_report():
    data = json_body()
    model = model_id(data)
    rows = data.get("rows")
    cases = get_cases()
    if not isinstance(rows, list) or len(rows) != len(cases):
        raise InputError("Для отчёта нужны все тестовые примеры.")
    try:
        by_id = {row["id"]: row for row in rows}
        clean = [{**case, **{m: by_id[case["id"]][m] for m in MODES}} for case in cases]
        report = make_structured_report(clean, model)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise InputError("Некорректные данные отчёта.") from exc
    return jsonify(report=report, filename=save_report(report))

@api.post("/structured/demo")
def structured_demo():
    data = json_body()
    scenario = data.get("scenario", "repair_first")
    if scenario not in SCENARIOS:
        raise InputError("Неизвестный сценарий.")
    if data.get("simulated", False) is True:
        return jsonify(simulated_demo(scenario))
    return jsonify(run_demo(model_id(data), generation_mode(data), scenario))


def parse_document_id(value):
    try:
        result = int(value)
        if not 0 < result <= 2**63 - 1:
            raise ValueError()
        return result
    except (ValueError, TypeError):
        raise InputError("Некорректный ID документа.") from None


@api.get("/documents")
def list_documents():
    return jsonify(documents=document_store.documents())


@api.post("/documents")
def upload_document():
    upload = request.files.get("docx")
    text = extract_docx(upload, config.MAX_DOCUMENT_CHARS)
    title = request.form.get("title", "").strip() or upload.filename
    new_id = document_store.add_document(title, upload.filename, text)
    return jsonify(id=new_id), 201


@api.get("/documents/<int:document_id>")
def show_document(document_id):
    return jsonify(document=document_store.document(parse_document_id(document_id)))


def tool_mode(data):
    mode = data.get("mode")
    if mode not in tool_benchmark.MODES:
        raise InputError("Некорректный режим вызова инструментов.")
    return mode


def check_tool_model(data):
    if not config.API_KEY:
        raise InputError("Не задан ROUTERAI_API_KEY в .env.")
    return model_id(data)


@api.post("/tools/chat")
def tools_chat():
    data = json_body()
    query = data.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > 12000:
        raise InputError("Введите запрос до 12 000 символов.")
    return jsonify(asyncio.run(run_tools(query.strip(), check_tool_model(data), tool_mode(data))))


@api.get("/tools/cases")
def tools_cases():
    return jsonify(cases=tool_benchmark.CASES)


@api.post("/tools/case")
def tools_case():
    data = json_body()
    case = next((c for c in tool_benchmark.CASES if c["id"] == data.get("case_id")), None)
    if case is None:
        raise InputError("Неизвестный тестовый пример.")
    return jsonify(asyncio.run(tool_benchmark.run_case(case, check_tool_model(data), tool_mode(data))))


@api.get("/tools/security")
def tools_security():
    rows = asyncio.run(tool_benchmark.security_checks())
    return jsonify(rows=rows, filename=save_report({"type": "tool_security", "rows": rows}))


@api.post("/tools/report")
def tools_report():
    data = json_body()
    try:
        rows = data["rows"]
        if len(rows) != len(tool_benchmark.CASES) or {r["id"] for r in rows} != {c["id"] for c in tool_benchmark.CASES}:
            raise ValueError()
        summary = tool_benchmark.summarize(rows)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise InputError("Некорректные данные эксперимента.") from None
    direct, mcp = summary["direct"], summary["mcp"]
    conclusion = (
        f"Успешность: прямой вызов {direct['success_rate']:.0%}, MCP {mcp['success_rate']:.0%}. "
        f"Среднее время MCP минус прямой вызов: {mcp['seconds'] - direct['seconds']:+.2f} с. "
        "MCP добавляет транспорт и стандартизирует обнаружение и переиспользование инструментов; "
        "оба варианта используют одни и те же функции и схемы."
    )
    report = {"model": model_id(data), "rows": rows, "summary": summary, "conclusion": conclusion}
    return jsonify(report=report, filename=save_report(report))

