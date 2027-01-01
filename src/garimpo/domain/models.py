"""Modelos do domínio, sem dependência de HTTP, banco ou Telegram."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Kind(StrEnum):
    JOB = "job"
    NOTICE = "notice"


class Modality(StrEnum):
    REMOTE = "remoto"
    HYBRID = "hibrido"
    ON_SITE = "presencial"


class Education(StrEnum):
    ELEMENTARY = "fundamental"
    HIGH_SCHOOL = "medio"
    TECHNICAL = "tecnico"
    COLLEGE = "superior"


class State(StrEnum):
    AC = "AC"
    AL = "AL"
    AM = "AM"
    AP = "AP"
    BA = "BA"
    CE = "CE"
    DF = "DF"
    ES = "ES"
    GO = "GO"
    MA = "MA"
    MG = "MG"
    MS = "MS"
    MT = "MT"
    PA = "PA"
    PB = "PB"
    PE = "PE"
    PI = "PI"
    PR = "PR"
    RJ = "RJ"
    RN = "RN"
    RO = "RO"
    RR = "RR"
    RS = "RS"
    SC = "SC"
    SE = "SE"
    SP = "SP"
    TO = "TO"


class RawItem(BaseModel):
    """Item como veio da fonte, já nos termos do domínio."""

    model_config = ConfigDict(frozen=True)

    source: str
    external_id: str
    kind: Kind
    url: str
    title: str
    text: str
    organization: str | None = None
    city: str | None = None
    state: State | None = None
    modality: Modality | None = None
    published_at: datetime | None = None
    deadline: datetime | None = None
    is_amendment: bool = False


class _Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    nome: Text
    cargos: list[Text] = Field(min_length=1)
    excluir: list[Text] = []
    estados: list[State] = []


class JobProfile(_Profile):
    tipo: Literal["vaga"]
    niveis: list[Text] = []
    aceitar_sem_nivel: bool = False
    modalidades: list[Modality] = []


class NoticeProfile(_Profile):
    tipo: Literal["concurso"]
    escolaridade: list[Education] = []


Profile = Annotated[JobProfile | NoticeProfile, Field(discriminator="tipo")]
