import json
from time import perf_counter
from pydantic import ValidationError
import config
from services.errors import LLMError

class Metrics:
    def __init__(self):
        self.calls = 0
        self.usages = []
        self.started = perf_counter()

    def as_dict(self):
        def total(key):
            values = [usage.get(key) for usage in self.usages]
            if len(values) != self.calls or not values:
                return None
            return sum(values) if all(isinstance(v, (int, float)) for v in values) else None

        return {
            "calls": self.calls,
            "seconds": round(perf_counter() - self.started, 3),
            "prompt_tokens": total("prompt_tokens"),
            "completion_tokens": total("completion_tokens"),
            "total_tokens": total("total_tokens"),
            "cost": total("cost"),
        }

class LLMClient:
    def __init__(self, model, metrics):
        if not config.API_KEY:
            raise LLMError("Не задан ROUTERAI_API_KEY в .env.")
        if not model or len(model) > 200:
            raise LLMError("Укажите идентификатор модели.")
        from openai import OpenAI
        self.sdk = OpenAI(api_key=config.API_KEY, base_url=config.BASE_URL,
                          timeout=90, max_retries=0)
        self.model = model
        self.metrics = metrics

    def complete(self, messages, structured=False):
        from openai import APIError, APIConnectionError, APITimeoutError
        self.metrics.calls += 1
        input_chars = sum(len(message["content"]) for message in messages)
        try:
            response = self.sdk.chat.completions.create(
                model=self.model, messages=messages,
                temperature=0 if structured else 0.7,
                max_tokens=config.MAX_OUTPUT_TOKENS,
            )
        except APITimeoutError as exc:
            raise LLMError("Превышено время ожидания модели.") from exc
        except APIConnectionError as exc:
            raise LLMError("Не удалось подключиться к RouterAI.") from exc
        except APIError as exc:
            code = getattr(exc, "status_code", None)
            if getattr(exc, "code", None) in ("context_length_exceeded", "context_window_exceeded") or code == 413:
                raise LLMError(f"Запрос превышает лимит контекста модели. "
                               f"Передано {input_chars} символов, включая промпт.") from exc
            raise LLMError(f"Ошибка RouterAI ({code or 'API'}). Проверьте ключ, модель и лимиты.") from exc
        return self.response_text(response, input_chars)

    def response_text(self, response, input_chars):
        usage = response.usage.model_dump() if response.usage else {}
        self.metrics.usages.append(usage)
        details = usage.get("completion_tokens_details") or {}
        diagnostic = (
            f"Модель: {self.model}; вход: {input_chars} символов; "
            f"токены входа: {usage.get('prompt_tokens') or 'н/д'}; "
            f"токены ответа: {usage.get('completion_tokens') if usage.get('completion_tokens') is not None else 'н/д'}; "
            f"токены рассуждения: {details.get('reasoning_tokens') if details.get('reasoning_tokens') is not None else 'н/д'}; "
            f"лимит ответа: {config.MAX_OUTPUT_TOKENS} токенов."
        )
        if not response.choices:
            raise LLMError(f"RouterAI не вернул ни одного варианта ответа. {diagnostic}")
        choice = response.choices[0]
        reason = choice.finish_reason or "не указан"
        # Check the stop reason before testing content: reasoning models may
        # exhaust their budget before producing any visible text.
        if reason == "length":
            raise LLMError(f"Достигнут лимит генерации или контекста модели. {diagnostic}")
        if reason == "content_filter":
            raise LLMError(f"Ответ остановлен фильтром провайдера. {diagnostic}")
        content = choice.message.content
        if not isinstance(content, str) or not content.strip():
            raise LLMError(f"Модель вернула пустой ответ (finish_reason: {reason}). {diagnostic}")
        return content

    def structured(self, prompt, data, schema):
        messages = [
            {"role": "system", "content": prompt + "\nВерни только JSON по схеме: "
             + json.dumps(schema.model_json_schema(), ensure_ascii=False)},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ]
        raw = self.complete(messages, structured=True).strip()
        if raw.startswith("```") and raw.endswith("```"):
            raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            return schema.model_validate_json(raw)
        except ValidationError as exc:
            raise LLMError("Некорректный JSON или нарушение схемы ответа LLM.") from exc

