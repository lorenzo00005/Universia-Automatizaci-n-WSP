"""Costo estimado de cada llamada al LLM, para medir consumo y aplicar el presupuesto mensual.

Precios en USD por millón de tokens. Los de caché de Haiku son una estimación (10 % y 125 %
del precio de entrada); si cambian los precios, se actualizan acá.
"""

from dataclasses import dataclass
from decimal import Decimal

from app.agent.llm import LLMUsage


@dataclass(frozen=True)
class Price:
    input: Decimal
    output: Decimal
    cache_write: Decimal
    cache_read: Decimal


PRICES: dict[str, Price] = {
    "claude-sonnet-5-5": Price(Decimal("2"), Decimal("10"), Decimal("2.5"), Decimal("0.10")),
    "claude-haiku-5-5": Price(Decimal("0.10"), Decimal("0.50"), Decimal("0.125"), Decimal("0.01")),
}
# Si el pedido lo respondió un modelo de fallback que no está en la tabla, se cobra como
# el más caro conocido para no subestimar.
DEFAULT_PRICE = Price(Decimal("4"), Decimal("20"), Decimal("5"), Decimal("0.40"))

MILLION = Decimal(1_000_000)


def cost_usd(model: str, usage: LLMUsage) -> Decimal:
    price = PRICES.get(model, DEFAULT_PRICE)
    total = (
        price.input * usage.input_tokens
        + price.output * usage.output_tokens
        + price.cache_write * usage.cache_write_tokens
        + price.cache_read * usage.cache_read_tokens
    ) / MILLION
    return total.quantize(Decimal("0.000001"))
