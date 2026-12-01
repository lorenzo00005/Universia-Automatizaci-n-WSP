"""Finanzas del negocio: ingresos y gastos cargados por WhatsApp (texto o comprobante)."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import Field
from sqlalchemy import func, select

from app.agent.tools.base import Tool, ToolContext, ToolError, ToolInput
from app.domains.audit.service import record
from app.domains.permissions.catalog import Perm
from app.models import FinanceEntry


def _money(value: Decimal, currency: str) -> str:
    sign = "-" if value < 0 else ""
    whole = f"{abs(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}{currency} {whole}"


class RegistrarIn(ToolInput):
    tipo: Literal["ingreso", "gasto"]
    monto: str = Field(description="Monto positivo, con punto decimal. Ej.: «15000.50».")
    moneda: Literal["ARS", "USD"] = "ARS"
    categoria: Literal[
        "ventas",
        "servicios",
        "insumos",
        "alquiler",
        "sueldos",
        "impuestos",
        "servicios_basicos",
        "publicidad",
        "otros",
    ] = "otros"
    descripcion: str = Field(default="", description="Qué fue, en pocas palabras.")
    fecha: str = Field(default="", description="AAAA-MM-DD. Vacío = hoy.")
    contraparte: str = Field(default="", description="Proveedor o cliente, si se sabe.")


async def registrar_movimiento(ctx: ToolContext, data: RegistrarIn) -> str:
    try:
        amount = Decimal(data.monto.replace(",", "."))
    except InvalidOperation as exc:
        raise ToolError("El monto no es un número válido.") from exc
    if amount <= 0 or amount > Decimal("1000000000"):
        raise ToolError("El monto tiene que ser mayor a cero.")
    occurred = ctx.local_date(data.fecha) if data.fecha else datetime.now(ctx.tz).date()
    from_photo = ctx.message is not None and ctx.message.kind in ("image", "document")
    entry = FinanceEntry(
        tenant_id=ctx.tenant_id,
        kind=data.tipo,
        amount=amount.quantize(Decimal("0.01")),
        currency=data.moneda,
        category=data.categoria,
        description=data.descripcion.strip(),
        occurred_on=occurred,
        counterparty=data.contraparte.strip()[:200],
        source="comprobante" if from_photo else "texto",
        message_id=ctx.message.id if ctx.message else None,
        created_by_user_id=ctx.user.id if ctx.user else None,
    )
    ctx.session.add(entry)
    await ctx.session.flush()
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="user",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="finanzas.registrar",
        tool="registrar_movimiento",
        input={"id": str(entry.id), "tipo": data.tipo, "monto": str(amount)},
    )
    return (
        f"Registrado {data.tipo}: {_money(entry.amount, entry.currency)} · {entry.category} · "
        f"{occurred:%d/%m/%Y} (ref. {str(entry.id)[:8]})."
    )


class ResumenIn(ToolInput):
    desde: str = Field(description="AAAA-MM-DD")
    hasta: str = Field(description="AAAA-MM-DD")


async def resumen_finanzas(ctx: ToolContext, data: ResumenIn) -> str:
    start, end = ctx.local_date(data.desde), ctx.local_date(data.hasta)
    rows = (
        await ctx.session.execute(
            select(
                FinanceEntry.currency,
                FinanceEntry.kind,
                FinanceEntry.category,
                func.sum(FinanceEntry.amount),
                func.count(),
            )
            .where(
                FinanceEntry.tenant_id == ctx.tenant_id,
                FinanceEntry.occurred_on >= start,
                FinanceEntry.occurred_on <= end,
            )
            .group_by(FinanceEntry.currency, FinanceEntry.kind, FinanceEntry.category)
            .order_by(
                FinanceEntry.currency, FinanceEntry.kind, func.sum(FinanceEntry.amount).desc()
            )
        )
    ).all()
    if not rows:
        return "No hay movimientos cargados en ese período."
    totals: dict[tuple[str, str], Decimal] = {}
    lines = []
    for currency, kind, category, total, count in rows:
        totals[(currency, kind)] = totals.get((currency, kind), Decimal(0)) + total
        lines.append(f"- {kind} · {category}: {_money(total, currency)} ({count})")
    summary = []
    for currency in sorted({c for c, _ in totals}):
        income = totals.get((currency, "ingreso"), Decimal(0))
        expense = totals.get((currency, "gasto"), Decimal(0))
        summary.append(
            f"{currency}: ingresos {_money(income, currency)}, gastos {_money(expense, currency)}, "
            f"resultado {_money(income - expense, currency)}"
        )
    return "\n".join([*summary, "Detalle:", *lines])


class UltimosIn(ToolInput):
    cantidad: int = Field(default=10, description="Cuántos movimientos mostrar (máx. 30).")


async def ultimos_movimientos(ctx: ToolContext, data: UltimosIn) -> str:
    rows = (
        (
            await ctx.session.execute(
                select(FinanceEntry)
                .where(FinanceEntry.tenant_id == ctx.tenant_id)
                .order_by(FinanceEntry.occurred_on.desc(), FinanceEntry.created_at.desc())
                .limit(max(1, min(data.cantidad, 30)))
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return "No hay movimientos cargados."
    return "\n".join(
        f"- {e.occurred_on:%d/%m} {e.kind} {_money(e.amount, e.currency)} · {e.category}"
        f"{' · ' + e.description if e.description else ''} (ref. {str(e.id)[:8]})"
        for e in rows
    )


TOOLS = [
    Tool(
        name="registrar_movimiento",
        description=(
            "Registra un ingreso o un gasto del negocio. Usala cuando alguien del equipo te "
            "cuenta un cobro o un pago, o te manda la foto de un comprobante o factura: leé "
            "el monto, la fecha y el proveedor de la imagen. Si falta el monto o no se lee "
            "bien, preguntá antes de registrar."
        ),
        input_model=RegistrarIn,
        handler=registrar_movimiento,
        audiences=frozenset({"interno"}),
        permission=Perm.FINANZAS_REGISTRAR,
        feature="asistente.personal",
    ),
    Tool(
        name="resumen_finanzas",
        description=(
            "Totales de ingresos, gastos y resultado entre dos fechas, por categoría. Usala "
            "para «cómo vengo este mes», «cuánto gasté en insumos», etc."
        ),
        input_model=ResumenIn,
        handler=resumen_finanzas,
        audiences=frozenset({"interno"}),
        permission=Perm.FINANZAS_VER,
        feature="asistente.personal",
    ),
    Tool(
        name="ultimos_movimientos",
        description="Lista los últimos ingresos y gastos cargados.",
        input_model=UltimosIn,
        handler=ultimos_movimientos,
        audiences=frozenset({"interno"}),
        permission=Perm.FINANZAS_VER,
        feature="asistente.personal",
    ),
]
