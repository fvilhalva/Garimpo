"""Contrato das fontes e acesso HTTP comum."""

import asyncio
from datetime import datetime
from typing import Any, Protocol

import httpx
import structlog

from garimpo.domain.models import RawItem

log = structlog.get_logger()

USER_AGENT = "garimpo/0.1"
ATTEMPTS = 3


class SourceError(Exception):
    """A fonte falhou ou respondeu num formato inesperado."""


class Source(Protocol):
    name: str

    async def fetch(self, since: datetime) -> list[RawItem]: ...


class HttpClient:
    """GET com pausa entre requisições e nova tentativa em falhas transitórias."""

    def __init__(self, client: httpx.AsyncClient, delay: float = 1, backoff: float = 3) -> None:
        self._client = client
        self._delay = delay
        self._backoff = backoff

    async def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        for attempt in range(1, ATTEMPTS + 1):
            await asyncio.sleep(self._delay)
            try:
                response = await self._client.get(url, params=params)
                if response.status_code != 429 and response.status_code < 500:
                    response.raise_for_status()
                    return response
                reason = f"HTTP {response.status_code}"
            except httpx.HTTPStatusError as error:
                raise SourceError(f"HTTP {error.response.status_code} em {url}") from error
            except httpx.TransportError as error:
                reason = type(error).__name__
            log.warning("requisicao_falhou", url=url, tentativa=attempt, motivo=reason)
            if attempt < ATTEMPTS:
                await asyncio.sleep(self._backoff * attempt)
        raise SourceError(f"{reason} em {url}, após {ATTEMPTS} tentativas")
