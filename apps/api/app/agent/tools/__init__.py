"""Registro de herramientas del agente, filtrado por audiencia, permisos y plan."""

from typing import Any

from app.agent.tools import (
    agenda,
    aprobaciones,
    configuracion,
    conocimiento,
    conversaciones,
    crm,
    finanzas,
    negocio,
    tareas,
)
from app.agent.tools.base import Tool, ToolContext, ToolError
from app.domains.entitlements.service import Entitlements

ALL_TOOLS: dict[str, Tool] = {
    t.name: t
    for module in (
        agenda,
        aprobaciones,
        conocimiento,
        configuracion,
        conversaciones,
        crm,
        finanzas,
        negocio,
        tareas,
    )
    for t in module.TOOLS
}


async def available(ctx: ToolContext) -> list[Tool]:
    """Herramientas que puede usar quien escribe. Orden fijo para no romper el caché."""
    ent = Entitlements(ctx.session)
    out: list[Tool] = []
    for tool in sorted(ALL_TOOLS.values(), key=lambda t: t.name):
        if ctx.audience not in tool.audiences:
            continue
        if tool.permission and tool.permission not in ctx.permissions:
            continue
        if (
            ctx.audience == "interno"
            and tool.team_permission
            and tool.team_permission not in ctx.permissions
        ):
            continue
        if tool.feature and not await ent.can_use(ctx.tenant_id, tool.feature):
            continue
        out.append(tool)
    return out


async def execute(
    ctx: ToolContext, allowed: list[Tool], name: str, raw: dict[str, Any]
) -> tuple[str, bool]:
    """Ejecuta una herramienta. Devuelve (resultado, es_error)."""
    tool = next((t for t in allowed if t.name == name), None)
    if tool is None:
        return f"La herramienta {name} no está disponible.", True
    try:
        data = tool.parse(raw)
        return await tool.handler(ctx, data), False
    except ToolError as exc:
        return str(exc), True


__all__ = ["ALL_TOOLS", "Tool", "ToolContext", "ToolError", "available", "execute"]
