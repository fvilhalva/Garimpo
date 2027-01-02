from collections.abc import AsyncGenerator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageReplyMarkup, SendMessage, TelegramMethod
from aiogram.types import Chat, InlineKeyboardMarkup, Message, Update
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from garimpo.application.alerts import Alerts
from garimpo.application.collect import collect
from garimpo.domain.models import JobProfile, Kind, NoticeProfile, RawItem
from garimpo.notify.base import RejectedMessage
from garimpo.notify.messages import describe
from garimpo.notify.telegram import (
    FeedbackButton,
    TelegramNotifier,
    create_bot,
    create_dispatcher,
    keyboard,
)
from garimpo.storage.repository import PendingItem, latest_items
from garimpo.storage.tables import Feedback, Item, ItemVersion, JobState, Notification, Run

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
NOW = datetime.now(UTC)
TZ = ZoneInfo("America/Sao_Paulo")
CHAT = 42
DEV = JobProfile(nome="Dev", tipo="vaga", cargos=["desenvolvedor*"])
TI = NoticeProfile(nome="TI", tipo="concurso", cargos=["analista de sistemas"])


class FakeSource:
    name = "fake"

    def __init__(self, *items: RawItem) -> None:
        self.items = list(items)
        self.error: Exception | None = None
        self.since: list[datetime] = []

    async def fetch(self, since: datetime) -> list[RawItem]:
        self.since.append(since)
        if self.error:
            raise self.error
        return self.items


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, int]] = []
        self.error: Exception | None = None

    async def send(self, text: str, items: Sequence[PendingItem] = (), first: int = 1) -> int:
        if self.error:
            raise self.error
        self.sent.append((text, len(items)))
        return len(self.sent)


def job(id_: str = "1", **changes: Any) -> RawItem:
    values: dict[str, Any] = {
        "source": "fake", "external_id": id_, "kind": Kind.JOB, "url": "https://x/1",
        "title": "Desenvolvedor Júnior", "text": "Descrição", "published_at": NOW,
    }  # fmt: skip
    return RawItem(**(values | changes))


async def count(sessions: Sessions, table: type[Any]) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(table)) or 0


async def test_collecting_twice_creates_nothing_new(sessions: Sessions) -> None:
    source = FakeSource(job(), job("2", title="Cozinheiro"))
    assert await collect(source, [DEV], sessions, NOW)
    assert await collect(source, [DEV], sessions, NOW + timedelta(hours=6))
    assert await count(sessions, Item) == 1
    assert await count(sessions, ItemVersion) == 1
    assert await count(sessions, Notification) == 1
    async with sessions() as session:
        runs = list(await session.scalars(select(Run).order_by(Run.id)))
    assert [(r.collected, r.new, r.filtered) for r in runs] == [(2, 1, 1), (2, 0, 1)]


async def test_changed_item_gets_version_and_notice(sessions: Sessions) -> None:
    source = FakeSource(job())
    await collect(source, [DEV], sessions, NOW)
    source.items = [job(text="Outra descrição")]
    await collect(source, [DEV], sessions, NOW)
    source.items = [job()]  # volta ao conteúdo original
    await collect(source, [DEV], sessions, NOW)
    assert await count(sessions, ItemVersion) == 2
    async with sessions() as session:
        kinds = list(await session.scalars(select(Notification.kind).order_by(Notification.id)))
        item = (await session.scalars(select(Item))).one()
        current = await session.get_one(ItemVersion, item.current_version_id)
    assert kinds == ["new", "changed", "changed"]
    assert current.text == "Descrição"


async def test_window_is_incremental_until_profiles_change(sessions: Sessions) -> None:
    source = FakeSource(job())
    for profile in (DEV, DEV, DEV.model_copy(update={"niveis": ["junior"]})):
        await collect(source, [profile], sessions, NOW)
    assert [NOW - since for since in source.since] == [
        timedelta(days=30), timedelta(days=7), timedelta(days=30),
    ]  # fmt: skip


async def test_failures_are_recorded_and_alerted_once_a_day(sessions: Sessions) -> None:
    source = FakeSource()
    source.error = ValueError("quebrou")
    for _ in range(4):
        assert not await collect(source, [DEV], sessions, NOW)
    async with sessions() as session:
        state = await session.get_one(JobState, "fake")
        assert (state.consecutive_failures, state.last_success_at) == (4, None)
    notifier = FakeNotifier()
    await Alerts(sessions, notifier, TZ).send_immediate(NOW)
    assert len(notifier.sent) == 1
    source.error = None
    assert await collect(source, [DEV], sessions, NOW)


async def test_only_the_relevant_gazette_excerpt_is_stored(sessions: Sessions) -> None:
    text = (
        "FULANO DE TAL "
        + "x " * 400
        + "edital de concurso público para Analista de Sistemas "
        + "y " * 800
    )
    notice = job(kind=Kind.NOTICE, title="Concurso", text=text)
    await collect(FakeSource(notice), [TI], sessions, NOW)
    async with sessions() as session:
        stored = (await session.scalars(select(ItemVersion.text))).one()
    assert "Analista de Sistemas" in stored
    assert "FULANO" not in stored
    assert len(stored) < 600


async def test_excerpts_never_split_words(sessions: Sessions) -> None:
    words = "administração municipal " * 40
    text = f"{words}edital de concurso público: Analista de Sistemas {words}"
    await collect(FakeSource(job(kind=Kind.NOTICE, text=text)), [TI], sessions, NOW)
    async with sessions() as session:
        [found] = await latest_items(session, Kind.NOTICE, NOW, 10)
    stored = found.version.text
    shown = next(line for line in describe(1, found, TZ).split("\n") if line.startswith("<i>"))
    for excerpt in (stored, shown.removeprefix("<i>").removesuffix("</i>")):
        assert excerpt.startswith("…")
        assert excerpt.endswith("…")
        assert set(excerpt.strip("…").split()) <= set(text.split())


async def test_short_notice_is_stored_whole(sessions: Sessions) -> None:
    text = "Edital de concurso público: Analista de Sistemas"
    await collect(FakeSource(job(kind=Kind.NOTICE, text=text)), [TI], sessions, NOW)
    async with sessions() as session:
        assert (await session.scalars(select(ItemVersion.text))).one() == text


async def test_listing_tells_amendments_apart(sessions: Sessions) -> None:
    source = FakeSource(job("1"), job("2", is_amendment=True))
    await collect(source, [DEV], sessions, NOW)
    async with sessions() as session:
        found = await latest_items(session, Kind.JOB, NOW, 10)
    labelled = {item.item.external_id: "Retificação" in describe(1, item, TZ) for item in found}
    assert labelled == {"1": False, "2": True}


async def test_digest_sends_each_item_once_and_is_never_silent(sessions: Sessions) -> None:
    expired = job("old", deadline=NOW - timedelta(days=1))
    source = FakeSource(*(job(str(i)) for i in range(7)), expired)
    await collect(source, [DEV], sessions, NOW)
    notifier = FakeNotifier()
    alerts = Alerts(sessions, notifier, TZ)
    await alerts.send_digest(NOW)
    assert [size for _, size in notifier.sent] == [0, 5, 2]
    await alerts.send_digest(NOW)
    assert len(notifier.sent) == 4
    assert "Nada novo" in notifier.sent[-1][0]


async def test_network_failure_keeps_item_and_rejection_does_not_loop(sessions: Sessions) -> None:
    await collect(FakeSource(job(is_amendment=True)), [DEV], sessions, NOW)
    notifier = FakeNotifier()
    alerts = Alerts(sessions, notifier, TZ)
    notifier.error = ConnectionError()
    with pytest.raises(ConnectionError):
        await alerts.send_immediate(NOW)
    notifier.error = RejectedMessage()
    await alerts.send_immediate(NOW)
    notifier.error = None
    await alerts.send_immediate(NOW)
    assert notifier.sent == []
    async with sessions() as session:
        assert (await session.scalars(select(Notification.status))).one() == "failed"


class RecordingSession(BaseSession):
    """Sessão do aiogram que registra as chamadas em vez de usar a rede."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,  # noqa: ASYNC109
    ) -> Any:
        self.calls.append(method)
        if isinstance(method, SendMessage):
            return Message(message_id=1, date=NOW, chat=Chat(id=CHAT, type="private"))
        return True

    async def close(self) -> None: ...

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,  # noqa: ASYNC109
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes]:
        raise NotImplementedError
        yield b""


def update(
    chat_id: int,
    *,
    text: str | None = None,
    data: str | None = None,
    markup: InlineKeyboardMarkup | None = None,
) -> Update:
    user = {"id": chat_id, "is_bot": False, "first_name": "x"}
    message: dict[str, Any] = {
        "message_id": 1, "date": 1, "chat": {"id": chat_id, "type": "private"}, "from": user,
    }  # fmt: skip
    if markup:
        message["reply_markup"] = markup.model_dump(exclude_none=True)
    if data is None:
        return Update.model_validate({"update_id": 1, "message": message | {"text": text}})
    query = {"id": "1", "from": user, "chat_instance": "1", "message": message, "data": data}
    return Update.model_validate({"update_id": 1, "callback_query": query})


async def test_telegram_serves_only_the_authorized_chat(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("garimpo.notify.telegram.SECONDS_BETWEEN_MESSAGES", 0)
    deadline = NOW + timedelta(days=2)
    await collect(FakeSource(job(deadline=deadline)), [DEV], sessions, NOW)
    async with sessions() as session:
        [found] = await latest_items(session, Kind.JOB, NOW, 10)
    bot = create_bot("1:teste")
    recorder = RecordingSession()
    bot.session = recorder
    notifier = TelegramNotifier(bot, CHAT)
    dispatcher = create_dispatcher(CHAT, sessions, notifier, TZ)
    like = FeedbackButton(item=found.item.id, version=found.version.id, liked=True).pack()
    dislike = FeedbackButton(item=found.item.id, version=found.version.id, liked=False).pack()

    await dispatcher.feed_update(bot, update(666, text="/vagas"))
    await dispatcher.feed_update(bot, update(666, data=like))
    assert recorder.calls == []
    assert await count(sessions, Feedback) == 0

    for command in ("/vagas", "/concursos", "/status"):
        await dispatcher.feed_update(bot, update(CHAT, text=command))
    sent = [call.text for call in recorder.calls if isinstance(call, SendMessage)]
    assert "Desenvolvedor Júnior" in sent[0]
    assert "Nada guardado" in sent[1]
    assert "1 vagas" in sent[2]

    await dispatcher.feed_update(bot, update(CHAT, data=like))
    assert isinstance(recorder.calls[-1], AnswerCallbackQuery)
    notifier_fake = FakeNotifier()
    alerts = Alerts(sessions, notifier_fake, TZ)
    await alerts.send_immediate(NOW)
    await alerts.send_immediate(NOW)
    assert len(notifier_fake.sent) == 1
    assert "Prazo próximo" in notifier_fake.sent[0][0]

    await dispatcher.feed_update(bot, update(CHAT, data=dislike))
    assert await count(sessions, Feedback) == 1
    async with sessions() as session:
        assert await latest_items(session, Kind.JOB, NOW, 10) == []


async def test_click_marks_the_chosen_button(sessions: Sessions) -> None:
    await collect(FakeSource(job("1"), job("2")), [DEV], sessions, NOW)
    async with sessions() as session:
        items = await latest_items(session, Kind.JOB, NOW, 10)
    bot = create_bot("1:teste")
    recorder = RecordingSession()
    bot.session = recorder
    dispatcher = create_dispatcher(CHAT, sessions, TelegramNotifier(bot, CHAT), TZ)
    markup = keyboard(items)
    assert markup is not None

    async def click(row: int, column: int) -> list[list[bool]] | None:
        """Clica e devolve quais botões ficaram marcados, ou None se nada foi editado."""
        nonlocal markup
        assert markup is not None
        data = markup.inline_keyboard[row][column].callback_data
        recorder.calls.clear()
        await dispatcher.feed_update(bot, update(CHAT, data=data, markup=markup))
        edits = [call for call in recorder.calls if isinstance(call, EditMessageReplyMarkup)]
        if not edits:
            return None
        markup = edits[0].reply_markup
        assert markup is not None
        return [[button.text.startswith("✅") for button in row] for row in markup.inline_keyboard]

    assert await click(0, 0) == [[True, False], [False, False]]
    assert await click(0, 0) is None
    assert await click(1, 1) == [[True, False], [False, True]]
    assert await click(0, 1) == [[False, True], [False, True]]
    assert await click(0, 0) == [[True, False], [False, True]]

    async with sessions() as session:
        [liked] = await latest_items(session, Kind.JOB, NOW, 10)
    again = keyboard([liked])
    assert again is not None
    assert again.inline_keyboard[0][0].text.startswith("✅")

    notifier = FakeNotifier()
    await Alerts(sessions, notifier, TZ).send_digest(NOW)
    assert [size for _, size in notifier.sent] == [0, 1]


async def test_messages_escape_content_and_respect_limits(sessions: Sessions) -> None:
    hostile = "<b>&" * 500
    raw = job(kind=Kind.NOTICE, title=hostile,
              text=f"Edital de concurso público: Analista de Sistemas {hostile}",
              organization=hostile, url='https://x/?a=1&b="2"')  # fmt: skip
    await collect(FakeSource(raw), [TI], sessions, NOW)
    async with sessions() as session:
        [found] = await latest_items(session, Kind.NOTICE, NOW, 10)
    text = describe(1, found, TZ)
    assert "<b>&" not in text
    assert 'href="https://x/?a=1&amp;b=&quot;2&quot;"' in text
    markup = keyboard([found])
    assert markup is not None
    for button in markup.inline_keyboard[0]:
        assert len((button.callback_data or "").encode()) <= 64
