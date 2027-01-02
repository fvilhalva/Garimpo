"""Caso de uso: coletar uma fonte, filtrar pelos perfis e enfileirar avisos."""

import hashlib
from collections.abc import Sequence
from datetime import datetime, timedelta

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from garimpo.domain.models import NoticeProfile, Profile, RawItem
from garimpo.domain.rules import matches, notice_span
from garimpo.sources.base import Source
from garimpo.storage import repository
from garimpo.storage.tables import Run

log = structlog.get_logger()

INITIAL_LOOKBACK = timedelta(days=30)
# Relê alguns dias: diários entram com atraso e downloads avulsos podem falhar.
OVERLAP = timedelta(days=7)
FAILURES_TO_ALERT = 3
EXCERPT_BEFORE = 150
EXCERPT_AFTER = 350


def profiles_hash(profiles: Sequence[Profile]) -> str:
    content = "\n".join(sorted(profile.model_dump_json() for profile in profiles))
    return hashlib.sha256(content.encode()).hexdigest()


def _excerpt(text: str, start: int, end: int) -> str:
    """Recorta sem partir palavras e marca com reticências o que ficou de fora."""
    start, end = max(0, start), min(len(text), end)
    if start > 0 and not text[start - 1].isspace():
        start = text.find(" ", start, end) + 1 or start
    if end < len(text) and not text[end].isspace():
        end = text.rfind(" ", start, end) if " " in text[start:end] else end
    before = "…" if start > 0 else ""
    after = "…" if end < len(text) else ""
    return before + text[start:end].strip() + after


def _stored_form(item: RawItem, profiles: Sequence[Profile]) -> RawItem:
    """De um diário, guarda só o trecho que interessa, não o que está em volta."""
    for profile in profiles:
        if isinstance(profile, NoticeProfile) and (span := notice_span(profile, item)):
            excerpt = _excerpt(item.text, span[0] - EXCERPT_BEFORE, span[1] + EXCERPT_AFTER)
            return item.model_copy(update={"text": excerpt})
    return item


async def collect(
    source: Source,
    profiles: Sequence[Profile],
    sessions: async_sessionmaker[AsyncSession],
    now: datetime,
) -> bool:
    current_hash = profiles_hash(profiles)
    async with sessions.begin() as session:
        state = await repository.job_state(session, source.name)
        state.last_attempt_at = now
        incremental = state.last_success_at if state.profiles_hash == current_hash else None
        run = Run(job=source.name, started_at=now)
        session.add(run)
        await session.flush()
        run_id = run.id
    since = incremental - OVERLAP if incremental else now - INITIAL_LOOKBACK

    counts = {"new": 0, "changed": 0, "seen": 0}
    filtered = 0
    try:
        raw_items = await source.fetch(since)
        async with sessions.begin() as session:
            for raw in raw_items:
                matched = [profile for profile in profiles if matches(profile, raw)]
                if not matched:
                    filtered += 1
                    continue
                stored = _stored_form(raw, matched)
                names = [profile.nome for profile in matched]
                counts[await repository.save_item(session, stored, names, now)] += 1
            state = await repository.job_state(session, source.name)
            state.last_success_at = now
            state.consecutive_failures = 0
            state.profiles_hash = current_hash
            finished = await session.get_one(Run, run_id)
            finished.status = "success"
            finished.finished_at = datetime.now(now.tzinfo)
            finished.collected = len(raw_items)
            finished.new = counts["new"]
            finished.changed = counts["changed"]
            finished.filtered = filtered
    except Exception as error:
        # Qualquer falha fica restrita a esta fonte; as outras seguem.
        log.exception("coleta_falhou", fonte=source.name)
        async with sessions.begin() as session:
            state = await repository.job_state(session, source.name)
            state.consecutive_failures += 1
            failed = await session.get_one(Run, run_id)
            failed.status = "failed"
            failed.finished_at = datetime.now(now.tzinfo)
            failed.errors = 1
            failed.error_summary = f"{type(error).__name__}: {error}"[:500]
            if state.consecutive_failures >= FAILURES_TO_ALERT:
                await repository.notify(session, f"stale:{source.name}:{now.date()}", "stale")
        return False
    log.info("coleta_concluida", fonte=source.name, filtrados=filtered, **counts)
    return True
