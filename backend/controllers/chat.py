from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StrictStr, field_validator

from controllers.streaming import ndjson_stream
from db import database_enabled
from services.accounts import SESSION_COOKIE, AccountService
from services.chat import ChatService, ChatServiceError
from services.context import Message, build_context


class ChatMessage(BaseModel):
    role: Literal['user', 'assistant']
    content: StrictStr

    @field_validator('content')
    @classmethod
    def validate_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError('Текст сообщения не может быть пустым.')
        return stripped


class ChatRequest(BaseModel):
    messages: list[ChatMessage]

    @field_validator('messages')
    @classmethod
    def validate_messages(cls, value: list[ChatMessage]) -> list[ChatMessage]:
        if len(value) == 0:
            raise ValueError('История сообщений не может быть пустой.')
        if value[-1].role != 'user':
            raise ValueError('Последнее сообщение в истории должно быть от пользователя.')
        return value


class ChatResponse(BaseModel):
    message: ChatMessage


router = APIRouter(prefix='/api', tags=['chat'])


def get_chat_service() -> ChatService:
    try:
        return ChatService()
    except ValueError as exc:
        raise ChatServiceError(500, 'configuration_error', str(exc)) from exc


async def _context(payload: ChatRequest, request: Request, service: ChatService) -> list[Message]:
    """What the model gets for a dialogue kept by the client: its newest part within the budget."""
    if database_enabled():
        accounts = await request.state.dishka_container.get(AccountService)
        await accounts.current_user(request.cookies.get(SESSION_COOKIE))
    history = [{'role': item.role, 'content': item.content} for item in payload.messages]
    return build_context(history[:-1], history[-1]['content'], service.context_budget)


@router.post('/chat', response_model=ChatResponse)
async def create_chat_reply(
    payload: ChatRequest,
    request: Request,
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> ChatResponse:
    reply_text = await service.generate_reply(await _context(payload, request, service))
    return ChatResponse(message=ChatMessage(role='assistant', content=reply_text))


@router.post('/chat/stream')
async def stream_chat_reply(
    payload: ChatRequest,
    request: Request,
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> StreamingResponse:
    async def finish(text: str) -> ChatResponse:
        return ChatResponse(message=ChatMessage(role='assistant', content=text))

    context = await _context(payload, request, service)
    return await ndjson_stream(service.stream_reply(context), finish)
