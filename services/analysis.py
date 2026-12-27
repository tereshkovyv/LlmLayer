from config import ROOT
from models.schemas import AnalysisResult
from services.errors import LLMError
from services.docx_parser import normalize

def prompt(name):
    return (ROOT / "prompts" / f"{name}.txt").read_text(encoding="utf-8")

def verify_evidence(result, paragraph, base_law):
    for item in result.contradictions:
        if normalize(item.base_law_fragment) not in normalize(base_law):
            raise LLMError("Цитата из базового закона отсутствует в источнике.")
        if normalize(item.new_law_fragment) not in normalize(paragraph):
            raise LLMError("Цитата из нового абзаца отсутствует в источнике.")
    return result

def one_shot(client, paragraph, base_law):
    data = {"new_paragraph": paragraph, "base_law": base_law}
    result = client.structured(prompt("one_shot"), data, AnalysisResult,
        validator=lambda result: verify_evidence(result, paragraph, base_law), stage="analysis")
    return verify_evidence(result, paragraph, base_law), []

def workflow(client, paragraph, base_law):
    preliminary, _ = one_shot(client, paragraph, base_law)
    stages = [{"name": "Первичный анализ", "data": preliminary.model_dump()}]

    data = {
        "new_paragraph": paragraph,
        "base_law": base_law,
        "preliminary_result": preliminary.model_dump(),
    }
    try:
        result = client.structured(prompt("verification"), data, AnalysisResult,
            validator=lambda result: verify_evidence(result, paragraph, base_law), stage="verification")
        verify_evidence(result, paragraph, base_law)
    except LLMError as exc:
        # Возвращаем только уже валидированное заключение и явно отмечаем,
        # что дополнительная проверка не завершилась.
        stages.append({
            "name": "Критическая проверка не завершена",
            "status": "fallback",
            "data": {"error": str(exc), "message": "Возвращён первичный результат без проверки."},
        })
        return preliminary, stages

    stages.append({
        "name": "Критическая проверка",
        "status": "verified",
        "data": {
            "status_changed": result.status != preliminary.status,
            "result": result.model_dump(),
        },
    })
    return result, stages

