"""Base de conocimiento: preguntas frecuentes y documentos del negocio.

La búsqueda es por palabras (texto completo de Postgres en español). La tabla ya tiene la
columna de embeddings (pgvector) para sumar búsqueda semántica más adelante.
"""

from pydantic import Field
from sqlalchemy import func, select

from app.agent.tools.base import Tool, ToolContext, ToolError, ToolInput
from app.domains.audit.service import record
from app.domains.permissions.catalog import Perm
from app.models import Document, DocumentChunk

CHUNK_CHARS = 900


def split_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """Corta por párrafos sin pasarse de `size` caracteres por trozo."""
    chunks: list[str] = []
    current = ""
    for para in [p.strip() for p in text.split("\n") if p.strip()]:
        while len(para) > size:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(para[:size])
            para = para[size:]
        if len(current) + len(para) + 1 > size:
            chunks.append(current)
            current = para
        else:
            current = f"{current}\n{para}" if current else para
    if current:
        chunks.append(current)
    return chunks


async def add_document(
    ctx: ToolContext, title: str, content: str, source: str = "manual"
) -> Document:
    doc = Document(tenant_id=ctx.tenant_id, title=title[:300], source=source, content=content)
    ctx.session.add(doc)
    await ctx.session.flush()
    for i, chunk in enumerate(split_text(content)):
        ctx.session.add(
            DocumentChunk(tenant_id=ctx.tenant_id, document_id=doc.id, position=i, content=chunk)
        )
    await ctx.session.flush()
    return doc


async def search(ctx: ToolContext, query: str, limit: int = 4) -> list[tuple[str, str]]:
    tsv = func.to_tsvector("spanish", DocumentChunk.content)
    tsq = func.websearch_to_tsquery("spanish", query)
    rows = (
        await ctx.session.execute(
            select(Document.title, DocumentChunk.content)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(DocumentChunk.tenant_id == ctx.tenant_id, tsv.op("@@")(tsq))
            .order_by(func.ts_rank(tsv, tsq).desc())
            .limit(limit)
        )
    ).all()
    if not rows:
        # Sin coincidencia exacta: probamos con cualquiera de las palabras.
        words = [w for w in query.split() if len(w) > 3][:6]
        if words:
            tsq_or = func.to_tsquery("spanish", " | ".join(words))
            rows = (
                await ctx.session.execute(
                    select(Document.title, DocumentChunk.content)
                    .join(Document, Document.id == DocumentChunk.document_id)
                    .where(DocumentChunk.tenant_id == ctx.tenant_id, tsv.op("@@")(tsq_or))
                    .order_by(func.ts_rank(tsv, tsq_or).desc())
                    .limit(limit)
                )
            ).all()
    return [(r[0], r[1]) for r in rows]


class BuscarIn(ToolInput):
    consulta: str = Field(description="Qué buscar, en palabras simples.")


async def buscar_conocimiento(ctx: ToolContext, data: BuscarIn) -> str:
    query = "".join(c if c.isalnum() or c.isspace() else " " for c in data.consulta).strip()
    if not query:
        raise ToolError("La consulta está vacía.")
    hits = await search(ctx, query)
    if not hits:
        return "No encontré nada sobre eso en la base de conocimiento."
    return "\n\n".join(f"[{title}]\n{content}" for title, content in hits)


class AgregarIn(ToolInput):
    titulo: str = Field(description="Título corto. Ej.: «Política de cancelación».")
    contenido: str = Field(description="El texto completo a guardar.")


async def agregar_conocimiento(ctx: ToolContext, data: AgregarIn) -> str:
    if len(data.contenido.strip()) < 10:
        raise ToolError("El contenido es muy corto.")
    doc = await add_document(ctx, data.titulo.strip(), data.contenido.strip())
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="user",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="conocimiento.agregar",
        tool="agregar_conocimiento",
        input={"document_id": str(doc.id), "titulo": doc.title},
    )
    return f"Guardado «{doc.title}». Ya lo puedo usar para responder."


TOOLS = [
    Tool(
        name="buscar_conocimiento",
        description=(
            "Busca en las preguntas frecuentes y documentos del negocio. Usala cuando la "
            "pregunta no se responde con info_negocio (políticas, procedimientos, detalles "
            "de servicios, garantías, etc.)."
        ),
        input_model=BuscarIn,
        handler=buscar_conocimiento,
        audiences=frozenset({"cliente", "interno"}),
        team_permission=Perm.CONOCIMIENTO_VER,
    ),
    Tool(
        name="agregar_conocimiento",
        description=(
            "Guarda información nueva en la base de conocimiento (una pregunta frecuente, "
            "una política, un procedimiento). Usala cuando el equipo te enseñe algo para "
            "responder a clientes."
        ),
        input_model=AgregarIn,
        handler=agregar_conocimiento,
        audiences=frozenset({"interno"}),
        permission=Perm.CONOCIMIENTO_GESTIONAR,
        feature="asistente.personal",
    ),
]
