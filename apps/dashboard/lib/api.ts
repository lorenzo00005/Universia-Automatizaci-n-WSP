// Cliente mínimo de la API. Todo pasa por /api en el mismo origen, así la cookie
// de sesión (httpOnly) viaja sola.

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  // Con FormData (archivos) el navegador arma el Content-Type con el boundary.
  const isForm = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const res = await fetch(`/api${path}`, {
    ...init,
    credentials: "include",
    headers: isForm ? init?.headers : { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    let detail = "Algo salió mal. Probá de nuevo.";
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {}
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export type Me = {
  id: string;
  email: string | null;
  name: string;
  is_operator: boolean;
  tenants: { id: string; name: string; role: string; permissions: string[] }[];
};

export type AdminTenant = {
  id: string;
  name: string;
  slug: string;
  status: string;
  timezone: string;
  training_mode: boolean;
  plan_key: string | null;
  subscription_status: string | null;
  members: number;
};

export type Plan = { key: string; name: string; price_usd: number };

export type ChatMessage = {
  id: string;
  direction: "in" | "out";
  sender: string;
  kind: string;
  body: string;
  payload: {
    buttons?: { id: string; title: string }[];
    list_rows?: { id: string; title: string }[];
    list_button?: string | null;
  };
  status: string;
  created_at: string;
};

export type ConversationSummary = {
  id: string;
  purpose: "internal" | "business";
  channel_kind: string;
  status: "bot" | "human" | "closed";
  title: string;
  phone: string | null;
  last_message_at: string | null;
  user_id: string | null;
};

export type Count = { label: string; count: number };

export type TenantMetrics = {
  days: number;
  inbound: number;
  outbound: number;
  conversations: number;
  handoffs: number;
  approvals_pending: number;
  approvals_approved: number;
  approvals_rejected: number;
  appointments: number;
  llm_cost_usd: string;
  llm_tokens: number;
  audio_minutes: string;
  intents: Count[];
  repeated_questions: Count[];
};
