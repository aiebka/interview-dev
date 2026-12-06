from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from models import Chat, ChatTurn
from services.chat import ChatServiceError

DEFAULT_TITLE = 'Новый чат'


class ChatStorage:
    """Chats and their turns in PostgreSQL. Every method is one short transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_chats(self, owner_id: UUID) -> list[Chat]:
        async with self.session.begin():
            rows = await self.session.scalars(
                select(Chat)
                .where(Chat.owner_id == owner_id, Chat.deleted_at.is_(None))
                .order_by(Chat.updated_at.desc(), Chat.id)
            )
            return list(rows)

    async def create(self, owner_id: UUID, chat_id: UUID) -> Chat:
        async with self.session.begin():
            await self.session.execute(
                insert(Chat)
                .values(id=chat_id, owner_id=owner_id, title=DEFAULT_TITLE)
                .on_conflict_do_nothing(index_elements=[Chat.id])
            )
            return await self._owned_chat(owner_id, chat_id)

    async def get(
        self, owner_id: UUID, chat_id: UUID, after: int = 0
    ) -> tuple[Chat, list[ChatTurn]]:
        """The chat and its turns that come after position `after`."""
        async with self.session.begin():
            chat = await self._owned_chat(owner_id, chat_id)
            return chat, await self._turns(chat_id, after)

    async def tail(self, owner_id: UUID, chat_id: UUID) -> tuple[Chat, list[ChatTurn]]:
        """The chat and the turns its summary does not cover yet."""
        async with self.session.begin():
            chat = await self._owned_chat(owner_id, chat_id)
            return chat, await self._turns(chat_id, chat.summary_upto)

    async def save_summary(self, owner_id: UUID, chat_id: UUID, upto: int, summary: str) -> None:
        """Move the summary forward to `upto`, unless a parallel request already got there."""
        async with self.session.begin():
            chat = await self._owned_chat(owner_id, chat_id, lock=True)
            if upto > chat.summary_upto:
                chat.summary, chat.summary_upto = summary, upto

    async def rename(self, owner_id: UUID, chat_id: UUID, title: str) -> Chat:
        async with self.session.begin():
            chat = await self._owned_chat(owner_id, chat_id, lock=True)
            chat.title = title
            chat.updated_at = datetime.now(UTC)
        return chat

    async def delete(self, owner_id: UUID, chat_id: UUID) -> None:
        async with self.session.begin():
            chat = await self._owned_chat(owner_id, chat_id, lock=True)
            chat.deleted_at = datetime.now(UTC)

    async def is_saved(self, owner_id: UUID, chat_id: UUID, turn_id: UUID, content: str) -> bool:
        """True when this turn is already in the chat, i.e. the request is a retry."""
        async with self.session.begin():
            await self._owned_chat(owner_id, chat_id)
            return await self._is_saved(chat_id, turn_id, content)

    async def add_turn(
        self, owner_id: UUID, chat_id: UUID, turn_id: UUID, content: str, answer: str
    ) -> None:
        """Append the turn at the next free position; a retry of a saved turn changes nothing."""
        async with self.session.begin():
            chat = await self._owned_chat(owner_id, chat_id, lock=True)
            if await self._is_saved(chat_id, turn_id, content):
                return
            chat.revision += 1
            self.session.add(
                ChatTurn(
                    chat_id=chat_id,
                    id=turn_id,
                    position=chat.revision,
                    user_content=content,
                    assistant_content=answer,
                )
            )
            if chat.revision == 1 and chat.title == DEFAULT_TITLE:
                chat.title = ' '.join(content.split())[:80]
            chat.updated_at = datetime.now(UTC)

    async def _owned_chat(self, owner_id: UUID, chat_id: UUID, *, lock: bool = False) -> Chat:
        # The session lives for the whole request, so always re-read the row from the database.
        statement = (
            select(Chat)
            .where(Chat.id == chat_id, Chat.owner_id == owner_id, Chat.deleted_at.is_(None))
            .execution_options(populate_existing=True)
        )
        if lock:
            statement = statement.with_for_update()
        chat = await self.session.scalar(statement)
        if chat is None:
            raise ChatServiceError(404, 'chat_not_found', 'Чат не найден.')
        return chat

    async def _turns(self, chat_id: UUID, after: int) -> list[ChatTurn]:
        rows = await self.session.scalars(
            select(ChatTurn)
            .where(ChatTurn.chat_id == chat_id, ChatTurn.position > after)
            .order_by(ChatTurn.position)
        )
        return list(rows)

    async def _is_saved(self, chat_id: UUID, turn_id: UUID, content: str) -> bool:
        turn = await self.session.get(ChatTurn, (chat_id, turn_id))
        if turn is None:
            return False
        if turn.user_content != content:
            raise ChatServiceError(409, 'turn_conflict', 'Этот запрос уже был отправлен.')
        return True
