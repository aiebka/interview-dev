"""Sending a turn: skip a retry of a saved turn, build the context, ask the model, save."""

import logging
from collections.abc import AsyncIterator
from uuid import UUID

import anyio

from models import Chat, ChatTurn
from services.chat import ChatService, ChatServiceError
from services.chat_storage import ChatStorage
from services.context import build_context, turns_to_fold

logger = logging.getLogger(__name__)


async def send_turn(
    storage: ChatStorage,
    service: ChatService,
    owner_id: UUID,
    chat_id: UUID,
    turn_id: UUID,
    content: str,
    *,
    stream: bool = False,
) -> AsyncIterator[str]:
    """Yield the answer in fragments. The turn is saved once the caller has read them all.

    No transaction or lock is held while the model is working. If the client disconnects while
    the answer is still coming, the model call is dropped and nothing is saved.
    """
    if await storage.is_saved(owner_id, chat_id, turn_id, content):
        return
    chat, turns = await _summarize_overflow(storage, service, owner_id, chat_id, content)
    history = [
        message
        for turn in turns
        for message in (
            {'role': 'user', 'content': turn.user_content},
            {'role': 'assistant', 'content': turn.assistant_content},
        )
    ]
    context = build_context(history, content, service.context_budget, chat.summary)
    answer = ''
    if stream:
        async for part in service.stream_reply(context):
            answer += part
            yield part
    else:
        answer = await service.generate_reply(context)
        yield answer
    answer = answer.strip()
    if not answer or '\0' in answer:
        raise ChatServiceError(502, 'invalid_reply', 'Получен некорректный ответ модели.')
    # The answer is complete and paid for: save it even if the client has just disconnected.
    with anyio.CancelScope(shield=True):
        await storage.add_turn(owner_id, chat_id, turn_id, content, answer)


async def _summarize_overflow(
    storage: ChatStorage, service: ChatService, owner_id: UUID, chat_id: UUID, content: str
) -> tuple[Chat, list[ChatTurn]]:
    """Return the chat and the turns to send as is, folding the oldest into the summary first
    when the dialogue no longer fits the budget."""
    chat, turns = await storage.tail(owner_id, chat_id)
    budget = service.context_budget
    sizes = [len(turn.user_content) + len(turn.assistant_content) for turn in turns]
    folded = turns[: turns_to_fold(sizes, len(content), budget)]
    if not folded:
        return chat, turns
    try:
        summary = await service.summarize(
            chat.summary, [(turn.user_content, turn.assistant_content) for turn in folded]
        )
    except ChatServiceError as exc:
        # The reply still works: build_context trims to the budget and the next message retries.
        logger.warning('Chat summary failed: %s', exc.code)
        return chat, turns
    await storage.save_summary(owner_id, chat_id, folded[-1].position, summary[: budget // 4])
    return await storage.tail(owner_id, chat_id)
