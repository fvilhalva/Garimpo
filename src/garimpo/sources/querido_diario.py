"""Concursos em diários oficiais municipais, pela API do Querido Diário."""

import hashlib
from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime, time
from urllib.parse import urlsplit

import structlog
from pydantic import BaseModel, TypeAdapter, ValidationError

from garimpo.domain.models import Kind, NoticeProfile, RawItem, State
from garimpo.domain.rules import (
    CONTEST_DISTANCE,
    EDUCATION_TERMS,
    contains,
    find_in_original,
    normalize,
)
from garimpo.sources.base import HttpClient, SourceError

log = structlog.get_logger()

URL = "https://api.queridodiario.org.br/gazettes"
TRUSTED_DOMAINS = (".queridodiario.org.br", ".queridodiario.ok.org.br")
PAGE_SIZE = 50
MAX_PAGES = 10
MAX_PASSAGE = 6000
IDENTITY_LENGTH = 200


class _Gazette(BaseModel):
    territory_id: str
    territory_name: str
    state_code: State
    date: date
    url: str
    txt_url: str | None = None


_GAZETTES = TypeAdapter(list[_Gazette])


def build_query(profiles: Sequence[NoticeProfile]) -> str:
    def any_of(terms: set[str]) -> str:
        cleaned = {term.removesuffix("*").replace('"', " ").strip() for term in terms}
        return "(" + " | ".join(f'"{term}"' for term in sorted(cleaned)) + ")"

    query = '"concurso público" + ' + any_of({c for p in profiles for c in p.cargos})
    if all(profile.escolaridade for profile in profiles):
        levels = {level for profile in profiles for level in profile.escolaridade}
        query += " + " + any_of({term for level in levels for term in EDUCATION_TERMS[level]})
    return query


def split_passages(text: str, terms: Sequence[str]) -> Iterator[tuple[str, str]]:
    """Separa o diário em trechos ao redor dos cargos; devolve (identidade, trecho)."""
    clusters: list[tuple[int, int]] = []
    for start, end in find_in_original(terms, text):
        if clusters:
            first, last = clusters[-1]
            if start - last <= CONTEST_DISTANCE and end - first <= MAX_PASSAGE:
                clusters[-1] = (first, end)
                continue
        clusters.append((start, end))
    for start, end in clusters:
        passage = text[max(0, start - CONTEST_DISTANCE) : end + CONTEST_DISTANCE]
        yield normalize(text[start : start + IDENTITY_LENGTH]), passage


class QueridoDiarioSource:
    name = "querido_diario"

    def __init__(self, http: HttpClient, profiles: Sequence[NoticeProfile]) -> None:
        self._http = http
        self._query = build_query(profiles)
        self._terms = sorted({cargo for profile in profiles for cargo in profile.cargos})

    async def _gazettes(self, since: datetime) -> list[_Gazette]:
        gazettes: dict[str, _Gazette] = {}
        for page in range(MAX_PAGES):
            params = {
                "querystring": self._query,
                "published_since": since.date().isoformat(),
                "sort_by": "descending_date",
                "size": PAGE_SIZE,
                "offset": page * PAGE_SIZE,
                "excerpt_size": 100,
                "number_of_excerpts": 1,
            }
            response = await self._http.get(URL, params)
            try:
                found = _GAZETTES.validate_python(response.json()["gazettes"])
            except (ValidationError, ValueError, KeyError, TypeError) as error:
                raise SourceError(
                    f"Querido Diário: formato inesperado ({type(error).__name__})"
                ) from error
            gazettes.update({gazette.url: gazette for gazette in found})
            if len(found) < PAGE_SIZE:
                break
        return list(gazettes.values())

    def _items(self, gazette: _Gazette, text: str) -> Iterator[RawItem]:
        for identity, passage in split_passages(text, self._terms):
            amendment = contains(["retifica*"], normalize(passage))
            # O mesmo edital sai em várias edições: a identidade vem do conteúdo.
            digest = hashlib.sha256(f"{amendment}|{identity}".encode()).hexdigest()[:20]
            yield RawItem(
                source=self.name,
                external_id=f"{gazette.territory_id}:{digest}",
                kind=Kind.NOTICE,
                url=gazette.url,
                title=f"Concurso em {gazette.territory_name}/{gazette.state_code}",
                text=" ".join(passage.split()),
                city=gazette.territory_name,
                state=gazette.state_code,
                published_at=datetime.combine(gazette.date, time(12), UTC),
                is_amendment=amendment,
            )

    async def fetch(self, since: datetime) -> list[RawItem]:
        items: dict[str, RawItem] = {}
        gazettes = [gazette for gazette in await self._gazettes(since) if gazette.txt_url]
        failures = 0
        for gazette in gazettes:
            url = gazette.txt_url or ""
            parts = urlsplit(url)
            if parts.scheme != "https" or not (parts.hostname or "").endswith(TRUSTED_DOMAINS):
                raise SourceError("Querido Diário: endereço de texto fora do domínio esperado")
            try:
                response = await self._http.get(url)
            except SourceError as error:
                # A próxima coleta relê os últimos dias e tenta este diário de novo.
                failures += 1
                log.warning("diario_ignorado", erro=str(error))
                continue
            for item in self._items(gazette, response.content.decode("utf-8", "replace")):
                items.setdefault(item.external_id, item)
        if gazettes and failures == len(gazettes):
            raise SourceError("Querido Diário: nenhum texto pôde ser baixado")
        return list(items.values())
