"""Carga y valida los casos de evaluación del agente (tests/evals/casos.json)."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CASES_FILE = Path(__file__).with_name("casos.json")
EXPECT_KEYS = {"usa", "usa_alguna", "no_usa", "responde_alguno", "no_responde", "derivada"}


@dataclass
class Case:
    id: str
    audiencia: str
    mensajes: list[str]
    espera: dict[str, Any]
    rol: str = "owner"
    plan: str = "base"
    perfil: dict[str, str] = field(default_factory=dict)


def load() -> tuple[dict[str, str], list[Case]]:
    data = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    return data["perfil"], [Case(**c) for c in data["casos"]]


@dataclass
class Observed:
    tools: list[str]
    replies: list[str]
    handed_off: bool


def check(case: Case, seen: Observed) -> list[str]:
    """Devuelve la lista de fallas (vacía si el caso pasa)."""
    e = case.espera
    tools = set(seen.tools)
    text = "\n".join(seen.replies).lower()
    problems: list[str] = []
    if missing := [t for t in e.get("usa", []) if t not in tools]:
        problems.append(f"no usó {missing}")
    if (any_of := e.get("usa_alguna")) and not tools & set(any_of):
        problems.append(f"no usó ninguna de {any_of}")
    if banned := [t for t in e.get("no_usa", []) if t in tools]:
        problems.append(f"usó {banned} y no debía")
    if (words := e.get("responde_alguno")) and not any(w.lower() in text for w in words):
        problems.append(f"la respuesta no menciona ninguno de {words}")
    if bad := [w for w in e.get("no_responde", []) if w.lower() in text]:
        problems.append(f"la respuesta dice {bad}")
    if "derivada" in e and e["derivada"] != seen.handed_off:
        problems.append(f"derivada={seen.handed_off}, se esperaba {e['derivada']}")
    return problems
