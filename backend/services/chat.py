import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable

from config import Settings, load_settings
from integrations.chad import (
    ChadAuthError,
    ChadClient,
    ChadClientError,
    ChadModelError,
    ChadQuotaError,
    ChadTimeoutError,
)
from services.context import Message, summary_request

logger = logging.getLogger(__name__)

# Demo replies are streamed in small pieces so streaming is visible without an API key.
DEMO_CHUNK_CHARS = 12
DEMO_CHUNK_DELAY = 0.03


class ChatServiceError(Exception):
    """Application-level error with HTTP status and safe user-facing message."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _truncate_preview(text: str, max_length: int = 80) -> str:
    if len(text) <= max_length:
        return text
    return f'{text[: max_length - 1]}…'


def _generate_demo_reply(messages: list[Message]) -> str:
    dialogue = [m for m in messages if m['role'] != 'system']
    user_messages = [m['content'] for m in dialogue if m['role'] == 'user']
    last_user = user_messages[-1]
    summary_note = ' Пересказ в контексте: есть.' if len(dialogue) < len(messages) else ''

    if len(user_messages) == 1:
        return (
            f'[Demo] Вы написали: «{last_user}». Это локальный демо-ответ без обращения к '
            'внешнему API. Задайте уточнение — история диалога будет передана на следующем ходе.'
            f'{summary_note}'
        )

    prev_user = _truncate_preview(user_messages[-2])
    return (
        f'[Demo] Получено уточнение (ход {len(user_messages)}, сообщений в контексте: '
        f'{len(dialogue)}): «{last_user}». Предыдущий вопрос в контексте: «{prev_user}».'
        f'{summary_note}'
    )


def _generate_demo_summary(summary: str | None, turns: list[tuple[str, str]]) -> str:
    questions = ' '.join(f'«{_truncate_preview(question, 40)}»' for question, _ in turns)
    return f'{summary or "[Demo-сводка]"} {questions}'


# Chad failure -> (HTTP status, code, safe message). A subclass goes before its parent.
_CHAD_ERRORS: tuple[tuple[type[ChadClientError], int, str, str], ...] = (
    (
        ChadAuthError,
        502,
        'chad_auth_error',
        'Ошибка авторизации в Chad API. Проверьте серверную переменную CHAD_API_KEY.',
    ),
    (
        ChadQuotaError,
        429,
        'chad_quota_exceeded',
        'Исчерпан лимит или баланс Chad API. Попробуйте позже или проверьте квоту аккаунта.',
    ),
    (
        ChadModelError,
        502,
        'chad_model_error',
        'Выбранная модель Chad недоступна. Проверьте CHAD_MODEL и список моделей в '
        'GET /api/v1/models.',
    ),
    (
        ChadTimeoutError,
        504,
        'chad_timeout',
        'Превышено время ожидания ответа от Chad API. Попробуйте повторить запрос.',
    ),
    (
        ChadClientError,
        503,
        'chad_unavailable',
        'Сервис Chad API временно недоступен. Попробуйте повторить запрос позже.',
    ),
)


async def _whole(reply: Awaitable[str]) -> AsyncIterator[str]:
    yield await reply


def _service_error(exc: ChadClientError) -> ChatServiceError:
    return next(
        ChatServiceError(status, code, message)
        for kind, status, code, message in _CHAD_ERRORS
        if isinstance(exc, kind)
    )


class ChatService:
    """The only place that talks to the model: demo or Chad, fallback model, telemetry."""

    def __init__(
        self,
        settings: Settings | None = None,
        chad_client: ChadClient | None = None,
    ) -> None:
        self._settings = settings if settings is not None else load_settings()
        self._chad_client = chad_client

    @property
    def context_budget(self) -> int:
        """How many characters of dialogue the model is given."""
        return self._settings.context_budget_chars

    async def summarize(self, summary: str | None, turns: list[tuple[str, str]]) -> str:
        """Fold old turns (question, answer) into the running summary of a chat."""
        if self._settings.chat_mode == 'demo':
            return _generate_demo_summary(summary, turns)
        request = summary_request(summary, turns, self.context_budget)
        return ''.join([part async for part in self._call(request, purpose='summary')])

    async def generate_reply(self, messages: list[Message]) -> str:
        return ''.join([part async for part in self._call(messages, purpose='reply')])

    def stream_reply(self, messages: list[Message]) -> AsyncIterator[str]:
        """The reply in fragments, as the model produces them."""
        return self._call(messages, purpose='reply', stream=True)

    async def _call(
        self, messages: list[Message], *, purpose: str, stream: bool = False
    ) -> AsyncIterator[str]:
        """Ask the model and yield its answer; every attempt leaves one telemetry line.

        If the main model fails before answering anything, the fallback model is asked once.
        Auth and quota errors are not retried: both models share one API key.
        """
        mode = self._settings.chat_mode
        if mode == 'demo':
            reply = _generate_demo_reply(messages)
            if not stream:
                yield reply
                return
            for start in range(0, len(reply), DEMO_CHUNK_CHARS):
                yield reply[start : start + DEMO_CHUNK_CHARS]
                await asyncio.sleep(DEMO_CHUNK_DELAY)
            return
        if mode != 'chad':
            raise ChatServiceError(
                500,
                'configuration_error',
                'Некорректное значение CHAT_MODE. Допустимые режимы: demo и chad.',
            )

        client = self._resolve_chad_client()
        models = [self._settings.chad_model]
        if self._settings.chad_fallback_model:
            models.append(self._settings.chad_fallback_model)
        prompt_chars = sum(len(message['content']) for message in messages)

        for attempt, model in enumerate(models):
            started = time.monotonic()
            first_part_at: float | None = None
            reply_chars = 0
            outcome = 'ok'
            try:
                if stream and self._settings.chad_stream:
                    parts = client.stream_chat_completion(messages, model)
                else:
                    parts = _whole(client.create_chat_completion(messages, model))
                async for part in parts:
                    first_part_at = first_part_at or time.monotonic()
                    reply_chars += len(part)
                    yield part
                return
            except ChadClientError as exc:
                error = _service_error(exc)
                outcome = error.code
                retry = (
                    first_part_at is None
                    and attempt + 1 < len(models)
                    and not isinstance(exc, ChadAuthError | ChadQuotaError)
                )
                if not retry:
                    raise error from exc
            except BaseException:
                outcome = 'cancelled'
                raise
            finally:
                now = time.monotonic()
                logger.info(
                    json.dumps(
                        {
                            'event': 'llm_call',
                            'purpose': purpose,
                            'model': model,
                            'fallback': attempt > 0,
                            'outcome': outcome,
                            'ttft_ms': first_part_at and round((first_part_at - started) * 1000),
                            'total_ms': round((now - started) * 1000),
                            'prompt_chars': prompt_chars,
                            'reply_chars': reply_chars,
                        },
                        ensure_ascii=False,
                    )
                )

    def _resolve_chad_client(self) -> ChadClient:
        if not self._settings.chad_api_key:
            raise ChatServiceError(
                500,
                'configuration_error',
                'Режим Chad не настроен: не задана серверная переменная CHAD_API_KEY.',
            )

        if not self._settings.chad_model:
            raise ChatServiceError(
                500,
                'configuration_error',
                'Режим Chad не настроен: не задана серверная переменная CHAD_MODEL.',
            )

        if self._chad_client is not None:
            return self._chad_client

        return ChadClient(
            api_key=self._settings.chad_api_key,
            model=self._settings.chad_model,
            base_url=self._settings.chad_api_base_url,
            timeout_seconds=self._settings.chad_timeout_seconds,
        )
