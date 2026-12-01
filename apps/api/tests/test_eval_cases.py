"""Los casos de evals están bien armados (corre siempre, sin llamar al modelo)."""

from app.agent.tools import ALL_TOOLS
from tests.evals.casos import EXPECT_KEYS, Observed, check, load


def test_eval_cases_are_valid() -> None:
    profile, cases = load()
    assert {"horarios", "servicios_y_precios"} <= profile.keys()
    assert len(cases) >= 30
    assert len({c.id for c in cases}) == len(cases)
    for c in cases:
        assert c.audiencia in {"cliente", "interno"}, c.id
        assert c.rol in {"owner", "admin", "employee"}, c.id
        assert c.mensajes and c.espera, c.id
        assert set(c.espera) <= EXPECT_KEYS, c.id
        for key in ("usa", "usa_alguna", "no_usa"):
            unknown = set(c.espera.get(key, [])) - ALL_TOOLS.keys()
            assert not unknown, f"{c.id}: herramientas desconocidas {unknown}"
        audience_ok = {n for n, t in ALL_TOOLS.items() if c.audiencia in t.audiences}
        needed = set(c.espera.get("usa", [])) | set(c.espera.get("usa_alguna", []))
        assert needed <= audience_ok | {"derivar_a_humano"}, c.id


def test_eval_check() -> None:
    _, cases = load()
    case = next(c for c in cases if c.id == "cli-precio-corte")
    assert check(case, Observed([], ["El corte sale $8.000"], False)) == []
    assert check(case, Observed([], ["Sale 5 mil"], True)) == [
        "la respuesta no menciona ninguno de ['8.000', '8000']",
        "derivada=True, se esperaba False",
    ]
