"""Caso de uso: enviar o resumo diário e os alertas imediatos."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from itertools import batched
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from garimpo.notify import messages
from garimpo.notify.base import Notifier, RejectedMessage
from garimpo.storage import repository
from garimpo.storage.repository import PendingItem

log = structlog.get_logger()

DEADLINE_NOTICE = timedelta(days=3)


class Alerts:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], notifier: Notifier, timezone: ZoneInfo
    ) -> None:
        self._sessions = sessions
        self._notifier = notifier
        self._timezone = timezone

    async def _deliver(
        self,
        text: str,
        ids: Sequence[int],
        now: datetime,
        items: Sequence[PendingItem] = (),
        first: int = 1,
    ) -> None:
        # Marca só depois de enviar: numa queda entre os dois, repete em vez de perder.
        message_id = None
        status = "sent"
        try:
            message_id = await self._notifier.send(text, items, first)
        except RejectedMessage as error:
            log.error("aviso_recusado", ids=list(ids), erro=str(error))
            status = "failed"
        async with self._sessions.begin() as session:
            await repository.mark_notifications(session, ids, status, now, message_id)

    async def _send_items(self, items: Sequence[PendingItem], now: datetime) -> None:
        numbered = enumerate(items, start=1)
        for group in batched(numbered, messages.ITEMS_PER_MESSAGE, strict=False):
            text = "\n\n".join(
                messages.describe(number, pending, self._timezone) for number, pending in group
            )
            pending_items = [pending for _, pending in group]
            ids = [pending.notification_id for pending in pending_items]
            await self._deliver(text, ids, now, pending_items, group[0][0])

    async def send_digest(self, now: datetime) -> None:
        async with self._sessions() as session:
            items = await repository.pending_items(session, repository.DIGEST_KINDS, now)
            states = await repository.job_states(session)
        failing = [state.job for state in states if state.consecutive_failures]
        header = messages.digest_header(items, now.astimezone(self._timezone), failing)
        # Sempre enviado, mesmo vazio: a falta do resumo indica que algo parou.
        await self._notifier.send(header)
        await self._send_items(items, now)

    async def send_immediate(self, now: datetime) -> None:
        async with self._sessions.begin() as session:
            await repository.queue_deadline_alerts(session, now, DEADLINE_NOTICE)
        async with self._sessions() as session:
            items = await repository.pending_items(session, ("amendment", "deadline"), now)
            notices = await repository.pending_system_notices(session)
        await self._send_items(items, now)
        for notification_id, key in notices:
            await self._deliver(messages.stale_source(key), [notification_id], now)
