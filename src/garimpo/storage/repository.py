"""Leituras e gravações usadas pelos casos de uso."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from garimpo.domain.models import Kind, RawItem
from garimpo.storage.tables import Feedback, Item, ItemVersion, JobState, Notification, Run

Saved = Literal["new", "changed", "seen"]
DIGEST_KINDS = ("new", "changed")


@dataclass(frozen=True)
class PendingItem:
    notification_id: int
    kind: str
    item: Item
    version: ItemVersion
    interested: bool | None = None


def content_hash(item: RawItem) -> str:
    fields = item.model_dump(mode="json", include={"title", "text", "deadline", "city", "modality"})
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


async def notify(session: AsyncSession, key: str, kind: str, version_id: int | None = None) -> None:
    """Enfileira um aviso; a chave única impede que ele se repita."""
    await session.execute(
        insert(Notification)
        .values(dedup_key=key, kind=kind, item_version_id=version_id)
        .on_conflict_do_nothing(index_elements=[Notification.dedup_key])
    )


async def save_item(
    session: AsyncSession, raw: RawItem, profiles: list[str], now: datetime
) -> Saved:
    item = await session.scalar(
        select(Item).where(Item.source == raw.source, Item.external_id == raw.external_id)
    )
    is_new = item is None
    if item is None:
        item = Item(source=raw.source, external_id=raw.external_id, kind=raw.kind.value)
        item.first_seen_at = now
    item.url = raw.url
    item.title = raw.title
    item.organization = raw.organization
    item.city = raw.city
    item.state = raw.state
    item.modality = raw.modality
    item.profiles = profiles
    item.published_at = raw.published_at
    item.deadline = raw.deadline
    item.last_seen_at = now
    session.add(item)
    await session.flush()

    digest = content_hash(raw)
    version = await session.scalar(
        select(ItemVersion).where(
            ItemVersion.item_id == item.id, ItemVersion.content_hash == digest
        )
    )
    if version is None:
        version = ItemVersion(item_id=item.id, content_hash=digest, text=raw.text, seen_at=now)
        session.add(version)
        await session.flush()
    if item.current_version_id == version.id:
        return "seen"
    item.current_version_id = version.id
    if is_new:
        kind = "amendment" if raw.is_amendment else "new"
        await notify(session, f"new:{item.id}", kind, version.id)
        return "new"
    await notify(session, f"changed:{version.id}", "changed", version.id)
    return "changed"


async def job_state(session: AsyncSession, job: str) -> JobState:
    await session.execute(insert(JobState).values(job=job).on_conflict_do_nothing())
    return (await session.scalars(select(JobState).where(JobState.job == job))).one()


async def fail_interrupted_runs(session: AsyncSession, now: datetime) -> None:
    await session.execute(
        update(Run)
        .where(Run.status == "running")
        .values(status="failed", finished_at=now, error_summary="interrompida")
    )


async def pending_items(
    session: AsyncSession, kinds: Sequence[str], now: datetime
) -> list[PendingItem]:
    rows = await session.execute(
        select(Notification.id, Notification.kind, Item, ItemVersion, Feedback.interested)
        .join(ItemVersion, ItemVersion.id == Notification.item_version_id)
        .join(Item, Item.id == ItemVersion.item_id)
        .outerjoin(Feedback, Feedback.item_id == Item.id)
        .where(
            Notification.status == "pending",
            Feedback.interested.is_distinct_from(False),
            Notification.kind.in_(kinds),
            or_(Item.deadline.is_(None), Item.deadline >= now),
        )
        .order_by(Item.kind, Item.published_at.desc(), Notification.id)
    )
    return [PendingItem(*row) for row in rows]


async def pending_system_notices(session: AsyncSession) -> list[tuple[int, str]]:
    rows = await session.execute(
        select(Notification.id, Notification.dedup_key)
        .where(Notification.status == "pending", Notification.item_version_id.is_(None))
        .order_by(Notification.id)
    )
    return [(row[0], row[1]) for row in rows]


async def mark_notifications(
    session: AsyncSession, ids: Sequence[int], status: str, now: datetime, message_id: int | None
) -> None:
    await session.execute(
        update(Notification)
        .where(Notification.id.in_(ids))
        .values(
            status=status,
            attempts=Notification.attempts + 1,
            sent_at=now if status == "sent" else None,
            message_id=message_id,
        )
    )


async def queue_deadline_alerts(session: AsyncSession, now: datetime, notice: timedelta) -> None:
    """Avisa do prazo próximo só nas vagas marcadas com "Interessa"."""
    rows = await session.scalars(
        select(Item)
        .join(Feedback, Feedback.item_id == Item.id)
        .where(Feedback.interested, Item.deadline.between(now, now + notice))
    )
    for item in rows:
        if item.deadline is not None:
            key = f"deadline:{item.id}:{item.deadline.date()}"
            await notify(session, key, "deadline", item.current_version_id)


async def latest_items(
    session: AsyncSession, kind: Kind, now: datetime, limit: int
) -> list[PendingItem]:
    rows = await session.execute(
        select(Item, ItemVersion, Notification.kind, Feedback.interested)
        .join(ItemVersion, ItemVersion.id == Item.current_version_id)
        # O aviso de item novo registra se ele já nasceu como retificação.
        .outerjoin(Notification, Notification.dedup_key == func.concat("new:", Item.id))
        .outerjoin(Feedback, Feedback.item_id == Item.id)
        .where(
            Item.kind == kind.value,
            or_(Item.deadline.is_(None), Item.deadline >= now),
            Feedback.interested.is_distinct_from(False),
        )
        .order_by(Item.published_at.desc(), Item.id.desc())
        .limit(limit)
    )
    return [
        PendingItem(0, "amendment" if kind == "amendment" else "listed", item, version, interested)
        for item, version, kind, interested in rows
    ]


async def save_feedback(
    session: AsyncSession, item_id: int, version_id: int, interested: bool, now: datetime
) -> bool:
    exists = await session.scalar(
        select(ItemVersion.id).where(ItemVersion.id == version_id, ItemVersion.item_id == item_id)
    )
    if exists is None:
        return False
    values = {"item_version_id": version_id, "interested": interested, "created_at": now}
    await session.execute(
        insert(Feedback)
        .values(item_id=item_id, **values)
        .on_conflict_do_update(index_elements=[Feedback.item_id], set_=values)
    )
    return True


async def job_states(session: AsyncSession) -> list[JobState]:
    return list(await session.scalars(select(JobState).order_by(JobState.job)))


async def count_items(session: AsyncSession) -> dict[str, int]:
    rows = await session.execute(select(Item.kind, func.count()).group_by(Item.kind))
    return {kind: count for kind, count in rows}
