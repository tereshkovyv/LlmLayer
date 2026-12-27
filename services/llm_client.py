from time import perf_counter
import config
from services.errors import LLMError
from services.structured_output import MODES, MAX_RETRIES, generate

class Metrics:
    def __init__(self):
        self.calls = 0
        self.usages = []
        self.attempts = []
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
            "retries": sum(item["attempt"] > 1 for item in self.attempts),
            "attempts": self.attempts,
        }

class LLMClient:
    def __init__(self, model, metrics, mode="prompt_only", max_retries=MAX_RETRIES, fault=None):
        if not config.API_KEY:
            raise LLMError("Не задан ROUTERAI_API_KEY в .env.")
        if not model or len(model) > 200:
            raise LLMError("Укажите идентификатор модели.")
        if mode not in MODES or type(max_retries) is not int or not 0 <= max_retries <= MAX_RETRIES:
            raise LLMError("Некорректный режим генерации или число повторов.")
        from openai import OpenAI
        self.sdk = OpenAI(api_key=config.API_KEY, base_url=config.BASE_URL,
                          timeout=90, max_retries=0)
        self.model = model
        self.metrics = metrics
        self.mode = mode
        self.max_retries = max_retries
        self.fault = fault

    def complete(self, messages, structured=False, response_format=None):
        from openai import APIError, APIConnectionError, APITimeoutError
        self.metrics.calls += 1
        input_chars = sum(len(message["content"]) for message in messages)
        try:
            options = {"response_format": response_format} if response_format else {}
            response = self.sdk.chat.completions.create(
                model=self.model, messages=messages,
                temperature=0 if structured else 0.7,
                max_tokens=config.MAX_OUTPUT_TOKENS,
                **options,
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
            if code == 400 and response_format:
                raise LLMError("RouterAI отклонил структурированный запрос (400). Проверьте поддержку "
                               "response_format и JSON Schema выбранной моделью. Режим не заменялся автоматически.") from exc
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

    def structured(self, prompt, data, schema, *, validator=None, stage="analysis"):
        return generate(self, prompt, data, schema, validator=validator, stage=stage)

