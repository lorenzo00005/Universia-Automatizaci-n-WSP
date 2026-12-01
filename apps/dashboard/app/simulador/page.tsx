"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, ApiError, type ChatMessage, type ConversationSummary, type Me } from "@/lib/api";
import { cn } from "@/lib/utils";

type Mode = "interno" | "cliente";

const MEDIA_LABELS: Record<string, string> = {
  image: "📷 Foto",
  document: "📄 Archivo",
  audio: "🎤 Audio",
};

export default function SimulatorPage() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [tenantId, setTenantId] = useState("");
  const [mode, setMode] = useState<Mode>("cliente");
  const [phone, setPhone] = useState("5491166660000");
  const [name, setName] = useState("Cliente de prueba");
  const [text, setText] = useState("");
  const [conversations, setConversations] = useState<Record<string, string>>({});
  // Mensajes y estado guardados por conversación, para no mezclar chats al cambiar de modo.
  const [chats, setChats] = useState<
    Record<string, { messages: ChatMessage[]; status: ConversationSummary["status"] | null }>
  >({});
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const key = `${tenantId}:${mode}:${mode === "cliente" ? phone : "yo"}`;
  const conversationId = conversations[key];
  const messages = (conversationId && chats[conversationId]?.messages) || [];
  const status = (conversationId && chats[conversationId]?.status) || null;

  useEffect(() => {
    api<Me>("/auth/me")
      .then((data) => {
        setMe(data);
        if (data.tenants[0]) setTenantId(data.tenants[0].id);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) router.replace("/login");
      });
  }, [router]);

  // En "Soy del equipo" se abre directo tu chat con el asistente, aunque todavía no le hayas
  // escrito: ahí llegan los pedidos de aprobación y los avisos de derivación.
  useEffect(() => {
    if (!me || !tenantId || mode !== "interno" || conversationId) return;
    const timer = setInterval(() => {
      api<ConversationSummary[]>(`/tenants/${tenantId}/conversations`)
        .then((convs) => {
          const mine = convs.find(
            (c) => c.purpose === "internal" && c.channel_kind === "simulator" && c.user_id === me.id,
          );
          if (mine) setConversations((prev) => ({ ...prev, [key]: mine.id }));
        })
        .catch(() => {});
    }, 1500);
    return () => clearInterval(timer);
  }, [me, tenantId, mode, conversationId, key]);

  const refresh = useCallback(async () => {
    if (!tenantId || !conversationId) return;
    const [msgs, convs] = await Promise.all([
      api<ChatMessage[]>(`/tenants/${tenantId}/conversations/${conversationId}/messages`),
      api<ConversationSummary[]>(`/tenants/${tenantId}/conversations`),
    ]);
    setChats((prev) => ({
      ...prev,
      [conversationId]: {
        messages: msgs,
        status: convs.find((c) => c.id === conversationId)?.status ?? null,
      },
    }));
  }, [tenantId, conversationId]);

  useEffect(() => {
    const timer = setInterval(() => void refresh().catch(() => {}), 1500);
    return () => clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length]);

  async function sendMessage(body: { text?: string; reply_id?: string }) {
    setError(null);
    try {
      const res = await api<{ conversation_id: string }>(`/tenants/${tenantId}/simulator/messages`, {
        method: "POST",
        body: JSON.stringify({ mode, phone, name, ...body }),
      });
      setConversations((prev) => ({ ...prev, [key]: res.conversation_id }));
      setText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo mandar.");
    }
  }

  async function sendFile(file: File) {
    setError(null);
    const form = new FormData();
    form.append("file", file);
    form.append("mode", mode);
    form.append("phone", phone);
    form.append("name", name);
    form.append("text", text);
    try {
      const res = await api<{ conversation_id: string }>(`/tenants/${tenantId}/simulator/media`, {
        method: "POST",
        body: form,
      });
      setConversations((prev) => ({ ...prev, [key]: res.conversation_id }));
      setText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo mandar el archivo.");
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (text.trim()) void sendMessage({ text });
  }

  async function toggleHandoff() {
    if (!conversationId) return;
    const action = status === "human" ? "release" : "takeover";
    await api(`/tenants/${tenantId}/conversations/${conversationId}/${action}`, { method: "POST" });
    await refresh();
  }

  if (!me) return <p className="text-muted">Cargando…</p>;
  if (me.tenants.length === 0)
    return <p className="text-muted">Necesitás estar en un negocio para usar el simulador.</p>;

  return (
    <div className="space-y-4">
      <header className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Simulador de WhatsApp</h1>
        <Link href="/" className="text-sm text-primary underline">
          Volver
        </Link>
      </header>

      <Card className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <select
            className="h-10 rounded-md border border-border bg-card px-3 text-sm"
            value={tenantId}
            onChange={(e) => setTenantId(e.target.value)}
          >
            {me.tenants.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
          <div className="flex rounded-md border border-border p-1">
            {(["cliente", "interno"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setMode(m)}
                className={cn(
                  "rounded px-3 py-1 text-sm",
                  mode === m ? "bg-primary text-primary-foreground" : "text-muted",
                )}
              >
                {m === "cliente" ? "Soy un cliente" : "Soy del equipo"}
              </button>
            ))}
          </div>
          {mode === "cliente" && conversationId && (
            <Button variant="outline" onClick={toggleHandoff}>
              {status === "human" ? "Devolver al asistente" : "Tomar la conversación"}
            </Button>
          )}
        </div>
        {mode === "cliente" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Input value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="Teléfono" />
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Nombre" />
          </div>
        )}
        <p className="text-xs text-muted">
          {mode === "cliente"
            ? "Escribís como un cliente a la línea del negocio."
            : "Escribís vos a la línea del asistente, como dueño o empleado."}
          {status === "human" && " La conversación la tiene una persona: el asistente no responde."}
        </p>
      </Card>

      <Card className="flex h-[28rem] flex-col p-0">
        <div className="flex-1 space-y-2 overflow-y-auto p-4">
          {!conversationId && <p className="text-sm text-muted">Mandá un mensaje para empezar.</p>}
          {messages.map((m) => (
            <div key={m.id} className={cn("flex", m.direction === "in" ? "justify-end" : "justify-start")}>
              <div
                className={cn(
                  "max-w-[80%] rounded-lg px-3 py-2 text-sm whitespace-pre-wrap",
                  m.direction === "in"
                    ? "bg-primary text-primary-foreground"
                    : "border border-border bg-background",
                )}
              >
                {m.kind in MEDIA_LABELS && (
                  <span className="block text-xs opacity-80">{MEDIA_LABELS[m.kind]}</span>
                )}
                {m.body}
                {m.direction === "out" && m.sender === "user" && (
                  <span className="mt-1 block text-xs opacity-60">Respondió una persona</span>
                )}
                {(m.payload.buttons ?? []).length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    {m.payload.buttons!.map((b) => (
                      <Button
                        key={b.id}
                        variant="outline"
                        className="h-8 px-3"
                        onClick={() => void sendMessage({ reply_id: b.id, text: b.title })}
                      >
                        {b.title}
                      </Button>
                    ))}
                  </div>
                )}
                {(m.payload.list_rows ?? []).length > 0 && (
                  <div className="mt-2 flex flex-col gap-1">
                    {m.payload.list_rows!.map((r) => (
                      <Button
                        key={r.id}
                        variant="ghost"
                        className="h-8 justify-start px-2"
                        onClick={() => void sendMessage({ reply_id: r.id, text: r.title })}
                      >
                        {r.title}
                      </Button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))}
          <div ref={bottom} />
        </div>
        <form onSubmit={onSubmit} className="flex gap-2 border-t border-border p-3">
          <label
            className="flex h-10 cursor-pointer items-center rounded-md border border-border px-3 text-sm"
            title="Mandar foto, PDF o audio"
          >
            📎
            <input
              type="file"
              accept="image/*,application/pdf,audio/*"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void sendFile(file);
                e.target.value = "";
              }}
            />
          </label>
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Escribí un mensaje" />
          <Button type="submit">Enviar</Button>
        </form>
      </Card>
      {error && <p className="text-sm text-red-600">{error}</p>}
    </div>
  );
}
