from pathlib import Path

import pytest

from garimpo.config import load_app_config
from garimpo.domain.models import JobProfile, Kind, Modality, NoticeProfile, RawItem, State
from garimpo.domain.rules import find_in_original, matches, normalize

CONFIG = load_app_config(Path(__file__).parents[2] / "config/garimpo.example.yaml")
JUNIOR = CONFIG.job_profiles[0]
CONTEST = CONFIG.notice_profiles[0]


def job(
    title: str, text: str = "", state: State | None = None, modality: Modality | None = None
) -> RawItem:
    return RawItem(
        source="t", external_id="1", kind=Kind.JOB, url="https://x", title=title, text=text,
        state=state, modality=modality,
    )  # fmt: skip


def notice(text: str, state: State = State.SP) -> RawItem:
    return RawItem(
        source="t", external_id="1", kind=Kind.NOTICE, url="https://x", title="t", text=text,
        state=state,
    )  # fmt: skip


@pytest.mark.parametrize(
    "title",
    [
        "Desenvolvedor(a) Back-end Júnior",
        "Pessoa Desenvolvedora de IA/RPA - Junior",
        "DESENVOLVEDOR FULL STACK JR",
        "Engenharia de Software Backend Jr (Java/Python/AWS)",
        "Analista de Dados Jr.",
        "Analista de Ciência de Dados Júnior",
        "Engenheiro de Dados Junior",
        "Desenvolvedor(a) de Automação | Júnior a Pleno",
    ],
)
def test_junior_titles_are_accepted(title: str) -> None:
    assert matches(JUNIOR, job(title))


@pytest.mark.parametrize(
    "title",
    [
        "Desenvolvedor Backend Pleno",
        "Cientista de Dados Sênior",
        "Estagiária em Análise de Dados",
        "Desenvolvedor(a) Front-end",
        "Analista de Desenvolvimento de Negócios Jr",
        "Analista de Planejamento Junior | Desenvolvimento Imobiliário",
        "Programador de Produção Junior",
    ],
)
def test_other_titles_are_rejected(title: str) -> None:
    assert not matches(JUNIOR, job(title))


def test_level_may_come_from_the_description_only_if_title_has_none() -> None:
    assert matches(JUNIOR, job("Engenheiro de Software", "Vaga de nível júnior."))
    assert not matches(JUNIOR, job("Engenheiro de Software Pleno", "Apoiar o time júnior."))
    relaxed = JUNIOR.model_copy(update={"aceitar_sem_nivel": True})
    assert matches(relaxed, job("Engenheiro de Software"))
    assert not matches(relaxed, job("Engenheiro de Software Sênior"))


def test_state_filter_keeps_remote_jobs() -> None:
    profile = JUNIOR.model_copy(update={"estados": [State.MS]})
    title = "Desenvolvedor Júnior"
    assert matches(profile, job(title, state=State.MS))
    assert matches(profile, job(title, modality=Modality.REMOTE))
    assert not matches(profile, job(title, state=State.SP))


def test_modality_filter() -> None:
    profile = JUNIOR.model_copy(update={"modalidades": [Modality.REMOTE]})
    assert matches(profile, job("Programador Jr", modality=Modality.REMOTE))
    assert not matches(profile, job("Programador Jr", modality=Modality.HYBRID))


def test_filters_work_for_any_field() -> None:
    nurse = JobProfile(nome="Saúde", tipo="vaga", cargos=["enfermeir*"])
    assert matches(nurse, job("Enfermeira Plena - UTI"))
    assert not matches(nurse, job("Desenvolvedor Júnior"))
    technician = NoticeProfile(
        nome="Técnico", tipo="concurso", cargos=["técnico de enfermagem"], escolaridade=["tecnico"]
    )
    text = "Edital de concurso público. Cargo: Técnico de Enfermagem. Requisito: curso técnico."
    assert matches(technician, notice(text))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ANALISTA DE\nSISTEMAS 40h. Ensino superior completo em TI.", True),
        ("Analista de Sistemas 40h. Ensino médio completo.", False),
        ("Vestibular: Ciência da Computação (bacharelado). Inscrições.", False),
        ("Nomear FULANA, Analista de Sistemas, ensino superior completo.", False),
    ],
    ids=["ti-superior", "nivel-medio", "vestibular", "ato-individual"],
)
def test_contest_rules(text: str, expected: bool) -> None:
    assert matches(CONTEST, notice(f"Edital. Concurso público 01/2026. {text}")) is expected


@pytest.mark.parametrize(
    "text",
    [
        "Plano de cargos. Analista de Sistemas, curso superior, 02 vagas, 40 horas.",
        "Ficam extintos os cargos vagos de Analista de Sistemas, Técnico de Nível Superior.",
        "O cargo de Analista de Sistemas, de nível superior, exige concurso público.",
    ],
)
def test_laws_about_positions_are_not_contests(text: str) -> None:
    assert not matches(CONTEST, notice(text))


def test_contest_state_and_kind_are_respected() -> None:
    text = "Edital de concurso público. Analista de Sistemas. Ensino superior completo."
    only_ms = CONTEST.model_copy(update={"estados": [State.MS]})
    assert not matches(only_ms, notice(text, State.SP))
    assert matches(only_ms, notice(text, State.MS))
    assert not matches(JUNIOR, notice(text))


def test_positions_refer_to_the_original_text() -> None:
    text = "Seção: Ciência  da\nComputação."
    [(start, end)] = find_in_original(["ciencia da computacao"], text)
    assert text[start:end] == "Ciência  da\nComputação"
    assert normalize("Desenvolvedor(a) Back-End/C#") == "desenvolvedor back end c#"
