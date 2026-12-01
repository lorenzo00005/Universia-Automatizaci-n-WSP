"""Proveedor de LLM guionado para tests: devuelve respuestas en orden y guarda los pedidos."""

import copy
import uuid
from collections.abc import Callable
from typing import Any

from app.agent.llm import LLMRequest, LLMResponse, LLMUsage

Step = LLMResponse | Callable[[LLMRequest], LLMResponse]


def text(body: str, model: str = "claude-sonnet-5-5") -> LLMResponse:
    return LLMResponse(
        content=[{"type": "text", "text": body}],
        stop_reason="end_turn",
        model=model,
        usage=LLMUsage(input_tokens=1000, output_tokens=100),
    )


def tool(name: str, args: dict[str, Any], *, say: str = "") -> LLMResponse:
    content: list[dict[str, Any]] = []
    if say:
        content.append({"type": "text", "text": say})
    content.append(
        {"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex[:12]}", "name": name, "input": args}
    )
    return LLMResponse(
        content=content,
        stop_reason="tool_use",
        model="claude-sonnet-5-5",
        usage=LLMUsage(input_tokens=1000, output_tokens=50, cache_read_tokens=800),
    )


def route(intencion: str = "consulta", pide_humano: bool = False) -> LLMResponse:
    import json

    return LLMResponse(
        content=[
            {
                "type": "text",
                "text": json.dumps({"intencion": intencion, "pide_humano": pide_humano}),
            }
        ],
        stop_reason="end_turn",
        model="claude-haiku-5-5",
        usage=LLMUsage(input_tokens=200, output_tokens=20),
    )


def refusal() -> LLMResponse:
    return LLMResponse(
        content=[], stop_reason="refusal", model="claude-sonnet-5-5", usage=LLMUsage()
    )


class ScriptedLLM:
    def __init__(self) -> None:
        self.steps: list[Step] = []
        self.requests: list[LLMRequest] = []

    def script(self, *steps: Step) -> None:
        self.steps.extend(steps)

    async def complete(self, req: LLMRequest) -> LLMResponse:
        # Copia: el orquestador sigue agregando mensajes a la misma lista.
        self.requests.append(copy.deepcopy(req))
        if not self.steps:
            raise AssertionError(f"Llamada al LLM no guionada (modelo {req.model}).")
        step = self.steps.pop(0)
        return step(req) if callable(step) else step

    @property
    def agent_requests(self) -> list[LLMRequest]:
        return [r for r in self.requests if r.model == "claude-sonnet-5-5"]
