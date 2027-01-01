"""Fontes com respostas reduzidas no formato real, sem rede."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import pytest_asyncio
import respx

from garimpo.domain.models import Education, Modality, NoticeProfile, State
from garimpo.sources import gupy, querido_diario
from garimpo.sources.base import HttpClient, SourceError
from garimpo.sources.gupy import GupySource
from garimpo.sources.querido_diario import QueridoDiarioSource, build_query

SINCE = datetime(2026, 12, 1, tzinfo=UTC)
TEXT_URL = "https://data.queridodiario.ok.org.br/1/a.txt"
CONTEST = NoticeProfile(
    nome="TI", tipo="concurso", cargos=["analista de sistemas"], escolaridade=[Education.COLLEGE]
)


@pytest_asyncio.fixture
async def http() -> AsyncIterator[HttpClient]:
    async with httpx.AsyncClient() as client:
        yield HttpClient(client, delay=0, backoff=0)


def gupy_job(id_: int, published: str = "2026-12-20T10:00:00.000Z") -> dict[str, Any]:
    return {
        "id": id_, "name": "Dev Jr &amp; Dados", "description": "<p>Texto</p>&nbsp;fim",
        "careerPageName": "Empresa", "jobUrl": "https://empresa.gupy.io/job/1",
        "publishedDate": published, "applicationDeadline": None, "workplaceType": "remote",
        "city": "", "state": "", "badges": {},
    }  # fmt: skip


def gazette(txt_url: str = TEXT_URL, url: str = "https://data/a.pdf") -> dict[str, Any]:
    return {
        "territory_id": "3534401", "territory_name": "Osasco", "state_code": "SP",
        "date": "2026-12-07", "url": url, "txt_url": txt_url, "excerpts": [], "edition": "1",
    }  # fmt: skip


@respx.mock
async def test_gupy_maps_fields_and_drops_old_jobs(http: HttpClient) -> None:
    jobs = [gupy_job(1), gupy_job(2, "2026-10-01T00:00:00Z")]
    respx.get(gupy.URL).respond(json={"data": jobs})
    [item] = await GupySource(http, ["dev*"]).fetch(SINCE)
    assert (item.external_id, item.title, item.text) == ("1", "Dev Jr & Dados", "Texto fim")
    assert (item.state, item.modality, item.city) == (None, Modality.REMOTE, None)


@respx.mock
async def test_gupy_paginates_until_incomplete_page(http: HttpClient) -> None:
    full = [gupy_job(i) for i in range(gupy.PAGE_SIZE)]
    # "total" repete o tamanho da página, como na API real.
    route = respx.get(gupy.URL)
    route.side_effect = [
        httpx.Response(200, json={"data": full, "pagination": {"total": 100}}),
        httpx.Response(200, json={"data": [gupy_job(999)], "pagination": {"total": 100}}),
    ]
    assert len(await GupySource(http, ["dev"]).fetch(SINCE)) == gupy.PAGE_SIZE + 1
    assert route.calls[1].request.url.params["offset"] == "100"


@respx.mock
async def test_gupy_zero_results_are_checked_with_control_search(http: HttpClient) -> None:
    empty: dict[str, Any] = {"data": []}
    respx.get(gupy.URL, params={"jobName": "raro"}).respond(json=empty)
    control = respx.get(gupy.URL, params={"jobName": gupy.CONTROL_TERM})
    control.respond(json={"data": [gupy_job(1)]})
    assert await GupySource(http, ["raro"]).fetch(SINCE) == []
    control.respond(json=empty)
    with pytest.raises(SourceError, match="controle"):
        await GupySource(http, ["raro"]).fetch(SINCE)


@respx.mock
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404),
        httpx.Response(200, json={"results": []}),
        httpx.Response(200, json={"data": [{"id": 1}]}),
        httpx.Response(200, text="<html>"),
    ],
    ids=["404", "sem-data", "campos", "html"],
)
async def test_gupy_format_changes_are_reported(http: HttpClient, response: httpx.Response) -> None:
    respx.get(gupy.URL).mock(return_value=response)
    with pytest.raises(SourceError):
        await GupySource(http, ["dev"]).fetch(SINCE)


@respx.mock
async def test_transient_errors_are_retried(http: HttpClient) -> None:
    route = respx.get("https://x/").mock(
        side_effect=[httpx.ReadTimeout("x"), httpx.Response(503), httpx.Response(200)]
    )
    assert (await http.get("https://x/")).status_code == 200
    route.side_effect = [httpx.Response(500)] * 3
    with pytest.raises(SourceError, match="3 tentativas"):
        await http.get("https://x/")


@respx.mock
async def test_same_contest_in_two_gazettes_is_one_item(http: HttpClient) -> None:
    other = "https://data.queridodiario.ok.org.br/1/b.txt"
    gazettes = [gazette(), gazette(other, "https://data/b.pdf")]
    respx.get(querido_diario.URL).respond(json={"gazettes": gazettes})
    row = "Analista de Sistemas 01 vaga. Ensino superior completo. " + "x" * 200
    respx.get(TEXT_URL).respond(text="Outro começo. " + row)
    respx.get(other).respond(text="Nada a ver. " * 30 + row)
    [item] = await QueridoDiarioSource(http, [CONTEST]).fetch(SINCE)
    assert (item.title, item.state) == ("Concurso em Osasco/SP", State.SP)
    assert not item.is_amendment


@respx.mock
async def test_amendment_is_a_separate_item(http: HttpClient) -> None:
    row = "Analista de Sistemas 01 vaga. Ensino superior completo. " + "x" * 200
    respx.get(querido_diario.URL).respond(json={"gazettes": [gazette()]})
    respx.get(TEXT_URL).respond(text=row + " " * 5000 + "Retificação do edital. " + row)
    items = await QueridoDiarioSource(http, [CONTEST]).fetch(SINCE)
    assert sorted(item.is_amendment for item in items) == [False, True]


@respx.mock
async def test_gazette_text_must_come_from_trusted_domain(http: HttpClient) -> None:
    body = {"gazettes": [gazette("https://data.queridodiario.org.br.evil.test/a.txt")]}
    respx.get(querido_diario.URL).respond(json=body)
    with pytest.raises(SourceError, match="domínio"):
        await QueridoDiarioSource(http, [CONTEST]).fetch(SINCE)


def test_query_requires_education_only_when_every_profile_does() -> None:
    assert '"ensino superior"' in build_query([CONTEST])
    any_level = CONTEST.model_copy(update={"escolaridade": []})
    assert "superior" not in build_query([CONTEST, any_level])
