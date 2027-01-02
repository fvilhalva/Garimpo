"""Telegram: envio, comandos e botões. Só atende ao chat autorizado."""

import asyncio
from collections.abc import Sequence
from contextlib import suppress
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from garimpo.domain.models import Kind
from garimpo.notify import messages
from garimpo.notify.base import RejectedMessage
from garimpo.storage import repository
from garimpo.storage.repository import PendingItem

LIST_SIZE = 10
SECONDS_BETWEEN_MESSAGES = 1.1  # o Telegram limita a cerca de uma por segundo no chat


CHOSEN = "✅ "


class FeedbackButton(CallbackData, prefix="fb"):
    item: int
    version: int
    liked: bool


def create_bot(token: str) -> Bot:
    return Bot(
        token,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
            link_preview=LinkPreviewOptions(is_disabled=True),
        ),
    )


def keyboard(items: Sequence[PendingItem], first: int = 1) -> InlineKeyboardMarkup | None:
    if not items:
        return None

    def button(number: int, pending: PendingItem, liked: bool) -> InlineKeyboardButton:
        data = FeedbackButton(item=pending.item.id, version=pending.version.id, liked=liked)
        label = "👍 Interessa" if liked else "👎 Não interessa"
        mark = CHOSEN if pending.interested is liked else ""
        return InlineKeyboardButton(text=f"{mark}{number}. {label}", callback_data=data.pack())

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [button(number, pending, True), button(number, pending, False)]
            for number, pending in enumerate(items, start=first)
        ]
    )


def mark_choice(markup: InlineKeyboardMarkup, choice: FeedbackButton) -> InlineKeyboardMarkup:
    """Move o ✅ para o botão escolhido, sem mexer nos outros itens da mensagem."""

    def marked(button: InlineKeyboardButton) -> InlineKeyboardButton:
        data = FeedbackButton.unpack(button.callback_data or "")
        if data.item != choice.item:
            return button
        text = button.text.removeprefix(CHOSEN)
        mark = CHOSEN if data.liked == choice.liked else ""
        return button.model_copy(update={"text": mark + text})

    rows = [[marked(button) for button in row] for row in markup.inline_keyboard]
    return InlineKeyboardMarkup(inline_keyboard=rows)


class TelegramNotifier:
    def __init__(self, bot: Bot, chat_id: int) -> None:
        self._bot = bot
        self._chat_id = chat_id

    async def send(self, text: str, items: Sequence[PendingItem] = (), first: int = 1) -> int:
        while True:
            try:
                message = await self._bot.send_message(
                    self._chat_id, text, reply_markup=keyboard(items, first)
                )
            except TelegramRetryAfter as error:
                await asyncio.sleep(error.retry_after)
            except TelegramBadRequest as error:
                raise RejectedMessage(error.message) from error
            else:
                await asyncio.sleep(SECONDS_BETWEEN_MESSAGES)
                return message.message_id


def create_dispatcher(
    chat_id: int,
    sessions: async_sessionmaker[AsyncSession],
    notifier: TelegramNotifier,
    timezone: ZoneInfo,
) -> Dispatcher:
    router = Router()
    router.message.filter(F.chat.id == chat_id)
    router.callback_query.filter(F.message.chat.id == chat_id)

    async def send_latest(kind: Kind) -> None:
        now = datetime.now(UTC)
        async with sessions() as session:
            items = await repository.latest_items(session, kind, now, LIST_SIZE)
        if not items:
            await notifier.send("Nada guardado por enquanto.")
        for start in range(0, len(items), messages.ITEMS_PER_MESSAGE):
            group = items[start : start + messages.ITEMS_PER_MESSAGE]
            text = "\n\n".join(
                messages.describe(number, pending, timezone)
                for number, pending in enumerate(group, start=start + 1)
            )
            await notifier.send(text, group, start + 1)

    @router.message(Command("vagas"))
    async def jobs(message: Message) -> None:
        await send_latest(Kind.JOB)

    @router.message(Command("concursos", "editais"))
    async def notices(message: Message) -> None:
        await send_latest(Kind.NOTICE)

    @router.message(Command("status"))
    async def status(message: Message) -> None:
        async with sessions() as session:
            states = await repository.job_states(session)
            counts = await repository.count_items(session)
        await notifier.send(messages.status(states, counts, timezone))

    @router.message(Command("start", "help"))
    async def usage(message: Message) -> None:
        await notifier.send("Comandos: /vagas, /concursos e /status")

    @router.callback_query(FeedbackButton.filter())
    async def feedback(query: CallbackQuery, callback_data: FeedbackButton) -> None:
        async with sessions.begin() as session:
            saved = await repository.save_feedback(
                session,
                callback_data.item,
                callback_data.version,
                callback_data.liked,
                datetime.now(UTC),
            )
        answer = "Interessa" if callback_data.liked else "Não interessa"
        await query.answer(f"Anotado: {answer}" if saved else "Este item não existe mais.")
        message = query.message
        if not saved or not isinstance(message, Message) or message.reply_markup is None:
            return
        markup = mark_choice(message.reply_markup, callback_data)
        if markup.model_dump() != message.reply_markup.model_dump():
            # A escolha já está gravada; em mensagens antigas o Telegram pode recusar a edição.
            with suppress(TelegramBadRequest):
                await message.edit_reply_markup(reply_markup=markup)

    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    return dispatcher
