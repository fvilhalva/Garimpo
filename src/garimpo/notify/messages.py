"""Textos enviados ao usuário, em HTML do Telegram."""

from collections.abc import Sequence
from datetime import UTC, datetime
from html import escape
from zoneinfo import ZoneInfo

from garimpo.storage.repository import PendingItem
from garimpo.storage.tables import JobState

ITEMS_PER_MESSAGE = 5
LABELS = {
    "changed": "🔄 Mudou",
    "amendment": "⚠️ Retificação",
    "deadline": "⏰ Prazo próximo",
}


def _cut(text: str, size: int) -> str:
    """Limita o tamanho sem partir a última palavra."""
    if len(text) <= size:
        return text
    kept = text[: size - 1]
    if not text[size - 1].isspace():
        kept = kept.rpartition(" ")[0] or kept
    return kept.rstrip() + "…"


def _date(value: datetime, timezone: ZoneInfo) -> str:
    return value.astimezone(timezone).strftime("%d/%m/%Y")


def describe(number: int, pending: PendingItem, timezone: ZoneInfo) -> str:
    """Cada bloco cabe em cerca de 700 caracteres; cinco ficam abaixo do limite de 4096."""
    item = pending.item
    label = LABELS.get(pending.kind)
    title = f'<a href="{escape(item.url)}">{escape(_cut(item.title, 120))}</a>'
    lines = [f"<b>{number}.</b> " + (f"{label}: " if label else "") + title]
    details = [item.organization, item.modality]
    if item.kind == "job" and item.city:
        details.append(f"{item.city}/{item.state}" if item.state else item.city)
    if text := " · ".join(detail for detail in details if detail):
        lines.append(escape(_cut(text, 150)))
    if item.kind == "notice":
        lines.append(f"<i>{escape(_cut(pending.version.text, 350))}</i>")
    dates = []
    if item.published_at:
        dates.append(f"publicado em {_date(item.published_at, timezone)}")
    if item.deadline:
        # A fonte informa o prazo como data à meia-noite UTC; converter voltaria um dia.
        dates.append(f"prazo {item.deadline.astimezone(UTC).strftime('%d/%m/%Y')}")
    if dates:
        lines.append(" · ".join(dates))
    lines.append(f"Filtro: {escape(_cut(', '.join(item.profiles), 80))}")
    return "\n".join(lines)


def digest_header(items: Sequence[PendingItem], today: datetime, failing: Sequence[str]) -> str:
    jobs = sum(pending.item.kind == "job" for pending in items)
    lines = [f"<b>Garimpo de {today.strftime('%d/%m')}</b>"]
    if items:
        lines.append(f"Vagas: {jobs} · Concursos: {len(items) - jobs}")
    else:
        lines.append("Nada novo desde o último resumo.")
    if failing:
        lines.append(f"⚠️ Com falha: {escape(', '.join(failing))}")
    return "\n".join(lines)


def stale_source(key: str) -> str:
    source = key.split(":")[1]
    return f"⚠️ A fonte <b>{escape(source)}</b> falhou várias vezes seguidas. Veja /status."


def status(states: Sequence[JobState], counts: dict[str, int], timezone: ZoneInfo) -> str:
    lines = [
        "<b>Status</b>",
        f"Guardados: {counts.get('job', 0)} vagas, {counts.get('notice', 0)} concursos",
    ]
    for state in states:
        when = (
            state.last_success_at.astimezone(timezone).strftime("%d/%m %H:%M")
            if state.last_success_at
            else "nunca"
        )
        failures = state.consecutive_failures
        suffix = f" · {failures} falha(s) seguida(s)" if failures else ""
        lines.append(f"{escape(state.job)}: último sucesso {when}{suffix}")
    return "\n".join(lines)
