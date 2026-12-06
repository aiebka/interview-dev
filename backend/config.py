import math
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_CHAD_API_BASE_URL = 'https://ask.chadgpt.ru/api/v1'
DEFAULT_CHAD_TIMEOUT_SECONDS = '30'
DEFAULT_CONTEXT_BUDGET_CHARS = '24000'


@dataclass(frozen=True)
class Settings:
    chat_mode: str
    chad_api_key: str
    chad_model: str
    chad_api_base_url: str
    chad_timeout_seconds: float
    context_budget_chars: int = int(DEFAULT_CONTEXT_BUDGET_CHARS)
    chad_fallback_model: str = ''
    chad_stream: bool = True


def load_env_files() -> None:
    """Load local .env files once at process startup without overriding shell env."""
    backend_dir = Path(__file__).resolve().parent
    repo_root = backend_dir.parent
    for env_path in (backend_dir / '.env', repo_root / '.env'):
        if env_path.is_file():
            load_dotenv(env_path, override=False)


def _parse_timeout(raw_value: str) -> float:
    try:
        timeout = float(raw_value)
    except ValueError as exc:
        raise ValueError(
            'Некорректное значение CHAD_TIMEOUT_SECONDS: ожидается положительное число.'
        ) from exc

    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError(
            'Некорректное значение CHAD_TIMEOUT_SECONDS: таймаут должен быть больше нуля.'
        )

    return timeout


def _parse_budget(raw_value: str) -> int:
    if not raw_value.isdecimal() or int(raw_value) == 0:
        raise ValueError(
            'Некорректное значение CONTEXT_BUDGET_CHARS: ожидается целое число больше нуля.'
        )
    return int(raw_value)


def load_settings() -> Settings:
    """Build immutable settings from current process environment variables."""
    chat_mode = os.environ.get('CHAT_MODE', 'demo').strip().lower()
    chad_api_key = os.environ.get('CHAD_API_KEY', '').strip()
    chad_model = os.environ.get('CHAD_MODEL', '').strip()
    chad_api_base_url = (
        os.environ.get('CHAD_API_BASE_URL', DEFAULT_CHAD_API_BASE_URL).strip().rstrip('/')
        or DEFAULT_CHAD_API_BASE_URL
    )
    raw_timeout = os.environ.get('CHAD_TIMEOUT_SECONDS', DEFAULT_CHAD_TIMEOUT_SECONDS).strip()
    chad_timeout_seconds = _parse_timeout(raw_timeout or DEFAULT_CHAD_TIMEOUT_SECONDS)
    raw_budget = os.environ.get('CONTEXT_BUDGET_CHARS', '').strip()

    return Settings(
        chat_mode=chat_mode,
        chad_api_key=chad_api_key,
        chad_model=chad_model,
        chad_api_base_url=chad_api_base_url,
        chad_timeout_seconds=chad_timeout_seconds,
        context_budget_chars=_parse_budget(raw_budget or DEFAULT_CONTEXT_BUDGET_CHARS),
        chad_fallback_model=os.environ.get('CHAD_FALLBACK_MODEL', '').strip(),
        chad_stream=os.environ.get('CHAD_STREAM', '').strip().lower() not in {'false', '0', 'no'},
    )
