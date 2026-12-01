"""Operación diaria del negocio: agenda (turnos) y finanzas (ingresos y gastos)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Date, DateTime, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TenantMixin, TimestampMixin


class AppointmentStatus(StrEnum):
    CONFIRMED = "confirmado"
    CANCELED = "cancelado"
    DONE = "realizado"


class Appointment(IdMixin, TimestampMixin, TenantMixin, Base):
    """Turno o evento en la agenda del negocio."""

    __tablename__ = "appointments"
    __table_args__ = (Index("ix_appointments_tenant_starts", "tenant_id", "starts_at"),)

    title: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default=AppointmentStatus.CONFIRMED)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL")
    )
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # Id del evento en Google Calendar (sincronizado vía n8n), si hay integración.
    external_id: Mapped[str | None] = mapped_column(String(200))


class FinanceKind(StrEnum):
    INCOME = "ingreso"
    EXPENSE = "gasto"


class FinanceEntry(IdMixin, TimestampMixin, TenantMixin, Base):
    """Movimiento de plata: lo carga el equipo por texto o con la foto de un comprobante."""

    __tablename__ = "finance_entries"
    __table_args__ = (Index("ix_finance_tenant_date", "tenant_id", "occurred_on"),)

    kind: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(3), default="ARS")
    category: Mapped[str] = mapped_column(String(60), default="otros")
    description: Mapped[str] = mapped_column(Text, default="")
    occurred_on: Mapped[date] = mapped_column(Date)
    counterparty: Mapped[str] = mapped_column(String(200), default="")
    source: Mapped[str] = mapped_column(String(20), default="texto")  # texto | comprobante
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id", ondelete="SET NULL")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    meta: Mapped[dict[str, object]] = mapped_column(JSONB, default=dict)
