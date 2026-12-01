"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Card } from "@/components/ui/card";
import { api, ApiError, type Me, type TenantMetrics } from "@/lib/api";

const INTENT_LABEL: Record<string, string> = {
  saludo: "Saludos",
  consulta: "Consultas",
  turno: "Turnos",
  compra: "Compras",
  precio_o_descuento: "Precios y descuentos",
  reclamo: "Reclamos",
  pide_humano: "Piden una persona",
  spam: "Spam",
  otro: "Otros",
};

function Stat({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <Card className="p-4">
      <p className="text-sm text-muted">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </Card>
  );
}

export default function MetricsPage() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [tenantId, setTenantId] = useState("");
  const [days, setDays] = useState(30);
  const [data, setData] = useState<TenantMetrics | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Me>("/auth/me")
      .then((m) => {
        setMe(m);
        const first = m.tenants.find((t) => t.permissions.includes("auditoria.ver"));
        if (first) setTenantId(first.id);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) router.replace("/login");
      });
  }, [router]);

  useEffect(() => {
    if (!tenantId) return;
    api<TenantMetrics>(`/tenants/${tenantId}/metrics?days=${days}`)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "No se pudo cargar."));
  }, [tenantId, days]);

  if (!me) return <p className="text-muted">Cargando…</p>;
  const tenants = me.tenants.filter((t) => t.permissions.includes("auditoria.ver"));
  if (tenants.length === 0)
    return <p className="text-muted">No tenés permiso para ver métricas de ningún negocio.</p>;

  const maxIntent = Math.max(1, ...(data?.intents ?? []).map((i) => i.count));

  return (
    <div className="space-y-4">
      <header className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Métricas</h1>
        <Link href="/" className="text-sm text-primary underline">
          Volver
        </Link>
      </header>
      <div className="flex flex-wrap gap-3">
        <select
          className="h-10 rounded-md border border-border bg-card px-3 text-sm"
          value={tenantId}
          onChange={(e) => setTenantId(e.target.value)}
        >
          {tenants.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
        <select
          className="h-10 rounded-md border border-border bg-card px-3 text-sm"
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
        >
          <option value={7}>Últimos 7 días</option>
          <option value={30}>Últimos 30 días</option>
          <option value={90}>Últimos 90 días</option>
        </select>
      </div>
      {error && <p className="text-sm text-red-600">{error}</p>}
      {data && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="Mensajes recibidos" value={data.inbound} />
            <Stat label="Mensajes enviados" value={data.outbound} />
            <Stat label="Conversaciones" value={data.conversations} />
            <Stat label="Pasadas a una persona" value={data.handoffs} />
            <Stat label="Turnos agendados" value={data.appointments} />
            <Stat
              label="Aprobaciones"
              value={data.approvals_approved + data.approvals_rejected}
              hint={`${data.approvals_pending} pendientes`}
            />
            <Stat label="Audios escuchados" value={`${data.audio_minutes} min`} />
            <Stat
              label="Costo del asistente"
              value={`US$ ${Number(data.llm_cost_usd).toFixed(2)}`}
              hint={`${data.llm_tokens.toLocaleString("es-AR")} tokens`}
            />
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <Card>
              <h2 className="font-medium">Qué preguntan los clientes</h2>
              {data.intents.length === 0 ? (
                <p className="mt-2 text-sm text-muted">Todavía no hay datos.</p>
              ) : (
                <ul className="mt-3 space-y-2">
                  {data.intents.map((i) => (
                    <li key={i.label} className="text-sm">
                      <div className="flex justify-between">
                        <span>{INTENT_LABEL[i.label] ?? i.label}</span>
                        <span className="tabular-nums text-muted">{i.count}</span>
                      </div>
                      <div className="mt-1 h-2 rounded bg-border">
                        <div
                          className="h-2 rounded bg-primary"
                          style={{ width: `${(i.count / maxIntent) * 100}%` }}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card>
              <h2 className="font-medium">Preguntas que se repiten</h2>
              <p className="mt-1 text-xs text-muted">
                Buenas candidatas para cargar en la base de conocimiento.
              </p>
              {data.repeated_questions.length === 0 ? (
                <p className="mt-2 text-sm text-muted">Todavía no hay preguntas repetidas.</p>
              ) : (
                <ul className="mt-3 divide-y divide-border text-sm">
                  {data.repeated_questions.map((q) => (
                    <li key={q.label} className="flex justify-between py-2">
                      <span>{q.label}</span>
                      <span className="tabular-nums text-muted">{q.count} veces</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
