import json
from time import perf_counter

from pydantic import ValidationError

from services.errors import LLMError

MODES = ("prompt_only", "json_schema")
MAX_RETRIES = 2


def response_format(mode, schema):
    if mode == "json_schema":
        return {"type": "json_schema", "json_schema": {
            "name": schema.__name__, "strict": True,
            "schema": schema.model_json_schema(),
        }}
    if mode == "prompt_only":
        return None
    raise ValueError("Неизвестный режим структурированной генерации.")


def reject_constant(value):
    raise ValueError(f"{value} не входит в стандарт JSON.")


def check_output(raw, schema, validator=None):
    """Distinguish JSON syntax, Pydantic contract and source checks."""
    trace = {"json_valid": False, "pydantic_valid": False, "business_valid": False}
    try:
        parsed = json.loads(raw, parse_constant=reject_constant)
    except (ValueError, TypeError) as exc:
        return None, {**trace, "error_type": "json", "error": str(exc)}
    trace["json_valid"] = True
    try:
        result = schema.model_validate(parsed)
    except ValidationError as exc:
        feedback = "; ".join(
            f"{'.'.join(map(str, item['loc'])) or 'model'}: {item['msg']} ({item['type']})"
            for item in exc.errors(include_input=False, include_context=False, include_url=False)
        )
        return None, {**trace, "error_type": "pydantic", "error": feedback}
    trace["pydantic_valid"] = True
    try:
        if validator is not None:
            validator(result)
    except LLMError as exc:
        return None, {**trace, "error_type": "business", "error": str(exc)}
    return result, {**trace, "business_valid": True, "error_type": None, "error": None}


def generate(client, prompt, data, schema, *, validator=None, stage="analysis"):
    mode, max_retries = client.mode, client.max_retries
    instructions = prompt + (
        "\nВерни только JSON. Укажи все поля. contradiction_count равен длине contradictions; "
        "needs_more_context=true только при insufficient_information. missing_information — "
        "описание недостающих сведений при true, иначе null."
    )
    if mode != "json_schema":
        instructions += "\nJSON Schema: " + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    base = [{"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
    messages = base
    fmt = response_format(mode, schema)

    for attempt in range(1, max_retries + 2):
        started = perf_counter()
        record = {"stage": stage, "mode": mode, "attempt": attempt, "injected": False}
        try:
            raw = client.complete(messages, structured=True, response_format=fmt)
        except LLMError as exc:
            client.metrics.attempts.append({**record, "json_valid": False,
                "pydantic_valid": False, "business_valid": False,
                "error_type": "api", "error": str(exc), "seconds": round(perf_counter()-started, 3)})
            raise

        # Deliberate corruption is available only in the controlled experiment.
        if client.fault is not None:
            replacement = client.fault(stage, attempt, raw)
            if replacement is not None:
                raw = replacement
                record["injected"] = True

        result, validation = check_output(raw, schema, validator)
        record.update(validation)
        record["seconds"] = round(perf_counter() - started, 3)
        if record["injected"]:
            record["injected_response"] = raw
        client.metrics.attempts.append(record)
        if result is not None:
            return result

        if attempt <= max_retries:
            feedback = "Исправь предыдущий ответ. Ошибка валидации: " + record["error"]
            record["feedback"] = feedback
            messages = [
                *base,
                {"role": "assistant", "content": raw},
                {"role": "user", "content": feedback + "\nВерни исправленный JSON целиком."},
            ]

    raise LLMError(f"Валидация не пройдена после {max_retries + 1} попыток: {record['error']}")
