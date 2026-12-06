from config import Settings, load_settings
from integrations.chad import (
    ChadAuthError,
    ChadClient,
    ChadModelError,
    ChadQuotaError,
    ChadTimeoutError,
    ChadUnavailableError,
)
from services.context import Message, summary_request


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


class ChatService:
    """Orchestrates demo and Chad chat completion flows."""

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
        return await self.generate_reply(summary_request(summary, turns, self.context_budget))

    async def generate_reply(self, messages: list[Message]) -> str:
        mode = self._settings.chat_mode
        if mode == 'demo':
            return _generate_demo_reply(messages)

        if mode != 'chad':
            raise ChatServiceError(
                500,
                'configuration_error',
                'Некорректное значение CHAT_MODE. Допустимые режимы: demo и chad.',
            )

        client = self._resolve_chad_client()
        try:
            return await client.create_chat_completion(messages)
        except ChadAuthError as exc:
            raise ChatServiceError(
                502,
                'chad_auth_error',
                'Ошибка авторизации в Chad API. Проверьте серверную переменную CHAD_API_KEY.',
            ) from exc
        except ChadQuotaError as exc:
            raise ChatServiceError(
                429,
                'chad_quota_exceeded',
                'Исчерпан лимит или баланс Chad API. '
                'Попробуйте позже или проверьте квоту аккаунта.',
            ) from exc
        except ChadModelError as exc:
            raise ChatServiceError(
                502,
                'chad_model_error',
                'Выбранная модель Chad недоступна. Проверьте CHAD_MODEL и список моделей в '
                'GET /api/v1/models.',
            ) from exc
        except ChadTimeoutError as exc:
            raise ChatServiceError(
                504,
                'chad_timeout',
                'Превышено время ожидания ответа от Chad API. Попробуйте повторить запрос.',
            ) from exc
        except ChadUnavailableError as exc:
            raise ChatServiceError(
                503,
                'chad_unavailable',
                'Сервис Chad API временно недоступен. Попробуйте повторить запрос позже.',
            ) from exc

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
