"""Regras puras: decidem se um item interessa a um perfil."""

import re
import unicodedata
from collections.abc import Iterable, Iterator
from functools import cache

from garimpo.domain.models import (
    Education,
    JobProfile,
    Modality,
    NoticeProfile,
    Profile,
    RawItem,
)

# Níveis usados para reconhecer que um título pede outra senioridade.
KNOWN_LEVELS = (
    "junior", "jr", "pleno", "pl", "senior", "sr", "ii", "iii", "iv", "especialista",
    "estagio", "estagiari*", "aprendiz", "trainee", "coordenador*", "supervisor*", "gerente",
    "diretor*", "lider", "tech lead", "staff", "principal",
)  # fmt: skip

EDUCATION_TERMS: dict[Education, tuple[str, ...]] = {
    Education.ELEMENTARY: ("ensino fundamental", "nivel fundamental", "fundamental completo"),
    Education.HIGH_SCHOOL: ("ensino medio", "nivel medio", "medio completo"),
    Education.TECHNICAL: ("curso tecnico", "nivel tecnico", "ensino tecnico", "tecnico completo"),
    Education.COLLEGE: (
        "ensino superior", "nivel superior", "curso superior", "superior completo",
        "superior em", "graduacao", "bacharel*", "diploma",
    ),
}  # fmt: skip

# Leis de cargos e salários também citam cargo e escolaridade; um edital cita os dois termos.
CONTEST_TERMS = ("concurso publico", "concursos publicos")
NOTICE_TERMS = ("edital", "editais")

# Atos sobre pessoas identificadas não são oportunidades e trazem dados pessoais.
NAMED_ACT_TERMS = ("nomear", "nomeia*", "nomead*", "exonera*", "convocad*", "empossad*", "cpf")

EDUCATION_DISTANCE = 400
CONTEST_DISTANCE = 1500


def normalize(text: str) -> str:
    """Minúsculas, sem acento nem pontuação, e sem a marca de gênero "(a)"."""
    text = re.sub(r"(?<=\w)(?:\((?:a|o|as|os)\)|/(?:a|o)\b)", "", text, flags=re.IGNORECASE)
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", plain.lower()).split())


@cache
def _pattern(terms: tuple[str, ...]) -> re.Pattern[str]:
    parts = [
        re.escape(normalize(term.removesuffix("*"))) + (r"\w*" if term.endswith("*") else "")
        for term in terms
    ]
    return re.compile(rf"(?<!\w)(?:{'|'.join(parts)})(?!\w)")


def find(terms: Iterable[str], normalized: str) -> Iterator[re.Match[str]]:
    terms = tuple(terms)
    return _pattern(terms).finditer(normalized) if terms else iter(())


def contains(terms: Iterable[str], normalized: str) -> bool:
    return next(find(terms, normalized), None) is not None


def find_in_original(terms: Iterable[str], text: str) -> list[tuple[int, int]]:
    """Como `find`, mas devolve posições do texto sem normalizar."""
    # Troca caractere por caractere, para as posições continuarem válidas.
    table = {ord(char): (normalize(char) or " ")[0] for char in set(text)}
    parts = [
        r"[\W_]+".join(map(re.escape, normalize(term.removesuffix("*")).split()))
        + (r"\w*" if term.endswith("*") else "")
        for term in terms
    ]
    pattern = re.compile(rf"(?<!\w)(?:{'|'.join(parts)})(?!\w)")
    return [match.span() for match in pattern.finditer(text.translate(table))]


def _level_matches(profile: JobProfile, title: str, text: str) -> bool:
    if not profile.niveis or contains(profile.niveis, title):
        return True
    if contains(KNOWN_LEVELS, title):
        return False
    return profile.aceitar_sem_nivel or contains(profile.niveis, text)


def _job_matches(profile: JobProfile, item: RawItem) -> bool:
    title = normalize(item.title)
    remote = item.modality is Modality.REMOTE
    return (
        contains(profile.cargos, title)
        and not contains(profile.excluir, title)
        and (not profile.modalidades or item.modality in profile.modalidades)
        # Vaga remota não tem estado: pode ser feita de qualquer lugar.
        and (not profile.estados or remote or item.state in profile.estados)
        and _level_matches(profile, title, normalize(item.text))
    )


def notice_span(profile: NoticeProfile, item: RawItem) -> tuple[int, int] | None:
    """Posição, no texto original, do cargo que atende ao perfil."""
    education = [term for level in profile.escolaridade for term in EDUCATION_TERMS[level]]
    for start, end in find_in_original(profile.cargos, item.text):
        near = normalize(item.text[max(0, start - EDUCATION_DISTANCE) : end + EDUCATION_DISTANCE])
        around = normalize(item.text[max(0, start - CONTEST_DISTANCE) : end + CONTEST_DISTANCE])
        if (
            (not education or contains(education, near))
            and contains(CONTEST_TERMS, around)
            and contains(NOTICE_TERMS, around)
            and not contains(profile.excluir, around)
            and not contains(NAMED_ACT_TERMS, near)
        ):
            return start, end
    return None


def _notice_matches(profile: NoticeProfile, item: RawItem) -> bool:
    in_state = not profile.estados or item.state in profile.estados
    return in_state and notice_span(profile, item) is not None


def matches(profile: Profile, item: RawItem) -> bool:
    if isinstance(profile, JobProfile):
        return item.kind == "job" and _job_matches(profile, item)
    return item.kind == "notice" and _notice_matches(profile, item)
