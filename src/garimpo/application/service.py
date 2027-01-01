"""Processo principal: agenda de jobs e Telegram no mesmo laço de eventos."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from garimpo.application.alerts import Alerts
from garimpo.application.backup import backup
from garimpo.application.collect import collect
from garimpo.application.schedule import daily_due, interval_due
from garimpo.config import AppConfig, Settings
from garimpo.domain.models import Profile
from garimpo.notify.telegram import TelegramNotifier, create_bot, create_dispatcher
from garimpo.sources.base import USER_AGENT, HttpClient, Source
from garimpo.sources.gupy import GupySource
from garimpo.sources.querido_diario import QueridoDiarioSource
from garimpo.storage import repository

log = structlog.get_logger()

Sessions = async_sessionmaker[AsyncSession]
TICK_SECONDS = 60
HTTP_TIMEOUT_SECONDS = 90  # o Querido Diário chega a levar dezenas de segundos
LOCK_ID = 0x6A71_0001
COLLECT_INTERVALS = {
    GupySource.name: timedelta(hours=6),
    QueridoDiarioSource.name: timedelta(hours=12),
}


class AlreadyRunningError(Exception):
    """Outro processo do Garimpo já usa este banco."""


@asynccontextmanager
async def single_instance(engine: AsyncEngine) -> AsyncIterator[None]:
    async with engine.connect() as connection:
        locked = await connection.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID})
        # Encerra a transação sem soltar a trava, que pertence à conexão.
        await connection.commit()
        if not locked:
            raise AlreadyRunningError
        try:
            yield
        finally:
            await connection.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})


@asynccontextmanager
async def open_sources(config: AppConfig) -> AsyncIterator[list[tuple[Source, Sequence[Profile]]]]:
    """Cria só as fontes que algum perfil usa."""
    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        http = HttpClient(client)
        sources: list[tuple[Source, Sequence[Profile]]] = []
        if jobs := config.job_profiles:
            terms = {cargo for profile in jobs for cargo in profile.cargos}
            sources.append((GupySource(http, terms), jobs))
        if notices := config.notice_profiles:
            sources.append((QueridoDiarioSource(http, notices), notices))
        yield sources


async def _run_job(
    sessions: Sessions, name: str, now: datetime, action: Callable[[], Awaitable[object]]
) -> None:
    async with sessions.begin() as session:
        (await repository.job_state(session, name)).last_attempt_at = now
    try:
        await action()
    except Exception:
        log.exception("job_falhou", job=name)
        async with sessions.begin() as session:
            (await repository.job_state(session, name)).consecutive_failures += 1
        return
    async with sessions.begin() as session:
        state = await repository.job_state(session, name)
        state.last_success_at = now
        state.consecutive_failures = 0


async def tick(
    settings: Settings,
    config: AppConfig,
    sessions: Sessions,
    sources: Sequence[tuple[Source, Sequence[Profile]]],
    alerts: Alerts,
) -> None:
    """Executa, um por vez, os jobs vencidos. A coleta vem antes do resumo."""
    async with sessions() as session:
        states = {state.job: state for state in await repository.job_states(session)}

    def times(job: str) -> tuple[datetime | None, datetime | None]:
        state = states.get(job)
        return (state.last_success_at, state.last_attempt_at) if state else (None, None)

    for source, profiles in sources:
        now = datetime.now(UTC)
        if interval_due(now, *times(source.name), COLLECT_INTERVALS[source.name]):
            await collect(source, profiles, sessions, now)

    now = datetime.now(UTC)
    directory = settings.backup_dir.expanduser()
    if interval_due(now, *times("backup"), timedelta(days=1)):
        await _run_job(
            sessions,
            "backup",
            now,
            lambda: asyncio.to_thread(backup, directory, settings.db_user, settings.db_name, now),
        )
    if daily_due(now, *times("resumo"), config.digest_time, config.timezone):
        await _run_job(sessions, "resumo", now, lambda: alerts.send_digest(now))
    await alerts.send_immediate(now)


async def collect_once(config: AppConfig, sessions: Sessions) -> bool:
    async with open_sources(config) as sources:
        results = [
            await collect(source, profiles, sessions, datetime.now(UTC))
            for source, profiles in sources
        ]
    return all(results)


async def run(
    settings: Settings, config: AppConfig, sessions: Sessions, token: str, chat_id: int
) -> None:
    async with sessions.begin() as session:
        await repository.fail_interrupted_runs(session, datetime.now(UTC))

    bot = create_bot(token)
    notifier = TelegramNotifier(bot, chat_id)
    dispatcher = create_dispatcher(chat_id, sessions, notifier, config.timezone)
    alerts = Alerts(sessions, notifier, config.timezone)

    async def schedule() -> None:
        async with open_sources(config) as sources:
            while True:
                try:
                    await tick(settings, config, sessions, sources, alerts)
                except Exception:
                    log.exception("ciclo_falhou")
                await asyncio.sleep(TICK_SECONDS)

    scheduler = asyncio.create_task(schedule())
    try:
        # Trata SIGINT e SIGTERM e retorna quando um deles chega.
        await dispatcher.start_polling(bot)
    finally:
        scheduler.cancel()
        await asyncio.gather(scheduler, return_exceptions=True)
