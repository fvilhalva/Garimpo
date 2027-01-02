"""Vagas do portal da Gupy. A API não é documentada e pode mudar sem aviso."""

import html
import re
from collections.abc import Iterable
from datetime import datetime

from pydantic import BaseModel, TypeAdapter, ValidationError

from garimpo.domain.models import Kind, Modality, RawItem, State
from garimpo.sources.base import HttpClient, SourceError

URL = "https://portal.gupy.io/api/job-search/jobs"
PAGE_SIZE = 100  # valores bem maiores, como 500, são recusados
MAX_PAGES = 10
CONTROL_TERM = "analista"  # comum demais para não ter nenhuma vaga

MODALITIES = {
    "remote": Modality.REMOTE,
    "hybrid": Modality.HYBRID,
    "on-site": Modality.ON_SITE,
}
STATES = {
    "Acre": "AC", "Alagoas": "AL", "Amazonas": "AM", "Amapá": "AP", "Bahia": "BA",
    "Ceará": "CE", "Distrito Federal": "DF", "Espírito Santo": "ES", "Goiás": "GO",
    "Maranhão": "MA", "Minas Gerais": "MG", "Mato Grosso do Sul": "MS", "Mato Grosso": "MT",
    "Pará": "PA", "Paraíba": "PB", "Pernambuco": "PE", "Piauí": "PI", "Paraná": "PR",
    "Rio de Janeiro": "RJ", "Rio Grande do Norte": "RN", "Rondônia": "RO", "Roraima": "RR",
    "Rio Grande do Sul": "RS", "Santa Catarina": "SC", "Sergipe": "SE", "São Paulo": "SP",
    "Tocantins": "TO",
}  # fmt: skip


class _Job(BaseModel):
    id: int
    name: str
    description: str
    careerPageName: str
    jobUrl: str
    publishedDate: datetime
    applicationDeadline: datetime | None = None
    workplaceType: str | None = None
    city: str | None = None
    state: str | None = None


_JOBS = TypeAdapter(list[_Job])


def _clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _to_item(job: _Job) -> RawItem:
    state = STATES.get(job.state or "")
    return RawItem(
        source=GupySource.name,
        external_id=str(job.id),
        kind=Kind.JOB,
        url=job.jobUrl,
        title=_clean(job.name),
        text=_clean(job.description),
        organization=_clean(job.careerPageName) or None,
        city=job.city or None,
        state=State(state) if state else None,
        modality=MODALITIES.get(job.workplaceType or ""),
        published_at=job.publishedDate,
        deadline=job.applicationDeadline,
    )


class GupySource:
    name = "gupy"

    def __init__(self, http: HttpClient, terms: Iterable[str]) -> None:
        self._http = http
        self._terms = sorted({term.removesuffix("*") for term in terms})

    async def _page(self, term: str, offset: int = 0) -> list[_Job]:
        response = await self._http.get(
            URL, {"jobName": term, "limit": PAGE_SIZE, "offset": offset}
        )
        try:
            return _JOBS.validate_python(response.json()["data"])
        except (ValidationError, ValueError, KeyError, TypeError) as error:
            raise SourceError(f"Gupy: formato inesperado ({type(error).__name__})") from error

    async def fetch(self, since: datetime) -> list[RawItem]:
        jobs: dict[int, _Job] = {}
        for term in self._terms:
            for page in range(MAX_PAGES):
                # O campo "total" da resposta não é confiável; o fim é a página incompleta.
                found = await self._page(term, page * PAGE_SIZE)
                jobs.update({job.id: job for job in found if job.publishedDate >= since})
                if len(found) < PAGE_SIZE or found[-1].publishedDate < since:
                    break
        if not jobs and not await self._page(CONTROL_TERM):
            raise SourceError("Gupy: nenhuma vaga, nem na busca de controle")
        return [_to_item(job) for job in jobs.values()]
