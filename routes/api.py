from flask import Blueprint, jsonify, request
import config
from services.analysis import one_shot, workflow
from services.benchmark import get_cases, run_case, make_report, save_report, METHODS
from services.errors import InputError, LLMError
from services.llm_client import LLMClient, Metrics
from services.docx_parser import extract_docx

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
    base_law = extract_docx(request.files.get("docx"), config.MAX_DOCUMENT_CHARS)
    metrics = Metrics()
    try:
        result, stages = method(LLMClient(model, metrics), paragraph, base_law)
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

