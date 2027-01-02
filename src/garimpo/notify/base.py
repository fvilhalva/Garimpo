"""Contrato de envio de avisos."""

from collections.abc import Sequence
from typing import Protocol

from garimpo.storage.repository import PendingItem


class RejectedMessage(Exception):
    """O canal recusou a mensagem; reenviar igual não adianta."""


class Notifier(Protocol):
    async def send(self, text: str, items: Sequence[PendingItem] = (), first: int = 1) -> int:
        """Envia o texto, com botões numerados a partir de `first`; devolve o id."""
        ...
