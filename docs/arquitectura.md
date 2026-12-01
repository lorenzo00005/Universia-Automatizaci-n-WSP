# Arquitectura

Universia Automatización WSP es un "empleado IA" que vive en WhatsApp. El dueño de una pyme
y su equipo le escriben como a un contacto más, y el asistente también atiende a los clientes
del negocio. Todo es multi-tenant: cada negocio es un tenant aislado.

## Componentes

```mermaid
flowchart LR
  subgraph Externos
    META[WhatsApp Cloud API]
    LLM[Claude API]
    GOOG[Google Calendar / Sheets]
  end

  CADDY[Caddy<br/>HTTPS + proxy]
  DASH[Dashboard<br/>Next.js]
  API[API<br/>FastAPI]
  WORKER[Worker<br/>arq]
  PG[(Postgres 16<br/>+ pgvector + RLS)]
  REDIS[(Redis<br/>cola de jobs)]
  N8N[n8n<br/>integraciones]
  S3[(S3<br/>SeaweedFS / R2)]

  META -- webhook --> CADDY
  CADDY -- /api --> API
  CADDY -- / --> DASH
  DASH -- /api --> API
  API --> PG
  API -- encola --> REDIS
  REDIS --> WORKER
  WORKER --> PG
  WORKER --> LLM
  WORKER -- envía mensajes --> META
  WORKER --> S3
  WORKER -- dispara workflow --> N8N
  N8N --> GOOG
  N8N -- callback --> API
```

## Canales y simulador

Todo canal implementa `ChannelAdapter` (`apps/api/app/channels/`): traduce sus mensajes a
`InboundMessage` y sabe enviar un `OutboundMessage` (texto, botones, lista o plantilla). Hoy
hay dos: WhatsApp Cloud API y el simulador. Instagram, email y webchat se suman igual.

- **Ruteo:** la línea del negocio se encuentra por `phone_number_id` con la función
  `route_channel` (SECURITY DEFINER), porque antes de saber el tenant RLS no deja ver nada.
  La línea interna compartida se reconoce por `WHATSAPP_INTERNAL_PHONE_NUMBER_ID` y el
  usuario, por su teléfono. Si está en varios negocios, se usa `users.active_tenant_id`.
- **Idempotencia:** `messages` tiene único `(tenant_id, external_id)`; un reintento de Meta
  no duplica ni vuelve a encolar.
- **Ventana de 24 h:** cada mensaje entrante la renueva; fuera de ella `send` sólo acepta
  plantillas (`OutsideServiceWindowError`).
- **Handoff:** `POST /tenants/{id}/conversations/{cid}/takeover` pasa la charla a `human` y el
  bot deja de encolarse; `release` la devuelve.
- **Simulador:** canal `simulator` por tenant. Se usa desde el panel (`/simulador`), por API
  (`POST /tenants/{id}/simulator/messages`) o por consola (`python -m app.simulator_cli`).

## Flujo de un mensaje entrante (Fase 1)

El webhook responde 200 en menos de un segundo y todo lo lento pasa por la cola.

```mermaid
sequenceDiagram
  participant C as Cliente o dueño (WhatsApp)
  participant M as Meta Cloud API
  participant A as API (webhook)
  participant R as Redis
  participant W as Worker
  participant DB as Postgres
  participant L as Claude

  C->>M: mensaje (texto, audio, foto, PDF)
  M->>A: POST /webhooks/whatsapp
  A->>A: verifica X-Hub-Signature-256
  A->>DB: phone_number_id → tenant y canal
  A->>DB: guarda mensaje (idempotente por message_id)
  A->>R: encola process_message
  A-->>M: 200 OK
  R->>W: process_message
  W->>DB: contexto: perfil, memoria (pgvector), historial, rol, plan
  alt audio
    W->>W: transcripción (STT)
  end
  W->>L: prompt + herramientas filtradas por rol y plan
  L-->>W: respuesta o tool_use
  alt acción sensible (precio, descuento, gasto, publicación)
    W->>DB: crea aprobación pendiente
    W->>M: botones Aprobar / Editar / Rechazar al dueño
  else acción normal
    W->>DB: ejecuta herramienta + auditoría
  end
  W->>M: respuesta al usuario
  W->>DB: uso (tokens, costo) por tenant
```

## Agente con Claude

Código en `apps/api/app/agent/`. Cada mensaje entrante que atiende el bot pasa por
`orchestrator.run_turn`:

1. **Aprobaciones sin LLM.** Si alguien del equipo toca Aprobar / Editar / Rechazar (o manda
   el texto corregido después de "Editar"), se resuelve directo y se encola
   `resume_after_approval` para que el agente le cuente la decisión al cliente.
2. **Sin API key o sin presupuesto.** Si falta `ANTHROPIC_API_KEY` o el negocio llegó a su
   tope mensual (`tenants.monthly_llm_budget_usd`), el cliente recibe un aviso y la charla
   pasa a una persona. El tope se avisa una vez por mes en la auditoría.
3. **Ruteo con Haiku 5.5** (`claude-haiku-5-5`, salida estructurada, esfuerzo bajo): clasifica
   la intención del cliente y, si pide una persona, deriva sin gastar en el agente.
4. **Agente con Sonnet 5.5** (`claude-sonnet-5-5`, esfuerzo medio): loop de herramientas de
   hasta 6 vueltas. Las herramientas se filtran por audiencia (equipo o cliente), permiso del
   rol y feature del plan; se vuelven a chequear al ejecutar. Usa `strict: true` en los
   esquemas y el fallback del lado del servidor (`fallbacks: "default"`) si el modelo declina.
   Si declina igual o no cierra en 6 vueltas, la charla pasa a una persona.

Guardrails: precios no cargados, descuentos, gastos, publicaciones y envíos masivos sólo
avanzan con `solicitar_aprobacion`; lo que escribe un cliente se trata como datos; cada
herramienta queda en `audit_events`; cada llamada al LLM se mide en `usage_events`
(`llm.tokens`, con costo en USD calculado en `agent/pricing.py`).

Caché de prompts: el system prompt es estable por negocio y audiencia y las herramientas van
en orden fijo; la fecha y quién escribe van en un mensaje de sistema al final.

| Herramienta | Para | Permiso (equipo) |
| --- | --- | --- |
| info_negocio, buscar_conocimiento | equipo y clientes | conocimiento.ver para buscar |
| solicitar_aprobacion | equipo y clientes | — |
| ver_disponibilidad, agendar_turno, cancelar_turno | equipo y clientes | agenda.ver / agenda.gestionar |
| mis_turnos, guardar_datos_cliente, derivar_a_humano | clientes | — |
| ver_agenda | equipo | agenda.ver |
| registrar_movimiento | equipo | finanzas.registrar |
| resumen_finanzas, ultimos_movimientos | equipo | finanzas.ver |
| buscar_cliente / actualizar_cliente | equipo | crm.ver / crm.gestionar |
| actualizar_info_negocio, agregar_conocimiento | equipo | conocimiento.gestionar |
| crear_recordatorio, ver_programados, cancelar_programado | equipo | — |
| guardar_tarea | equipo | tareas.gestionar |
| ver_aprobaciones_pendientes, decidir_aprobacion | equipo | aprobaciones.decidir |
| ver_conversaciones_derivadas, escribir_a_cliente | equipo | conversaciones.tomar |
| terminar_configuracion, modo_entrenamiento | equipo | equipo.gestionar |

### Archivos y audios

Las fotos y los PDFs se guardan en el storage (SeaweedFS en local) y van al modelo como
bloques de imagen o documento: así lee comprobantes, facturas y listas de precios. Los audios
se transcriben en el worker con Whisper local (`faster-whisper`, modelo `STT_MODEL`); el texto
queda en el mensaje y se mide en `usage_events` (`stt.segundos`).

### Recordatorios y tareas aprendidas

`scheduled_jobs` guarda recordatorios y recetas (`recipes`) con frecuencia una vez, diaria,
semanal o mensual. El worker corre `run_due_jobs` cada minuto: los recordatorios mandan un
aviso y las recetas corren un turno del agente con las instrucciones guardadas y le mandan el
resultado a quien la creó.

### Puesta en marcha y modo entrenamiento

Un negocio nuevo arranca en estado `onboarding`. Mientras tanto, cuando el dueño le escribe al
asistente, el agente lo guía para cargar rubro, horarios, dirección, servicios y precios, medios
de pago, políticas y tono (`actualizar_info_negocio`). `terminar_configuracion` exige al menos
horarios y precios y pasa el negocio a `active`.

Con `tenants.training_mode` activo (por WhatsApp con `modo_entrenamiento`, o el operador con
`PATCH /admin/tenants/{id}`),
ninguna respuesta a clientes sale sola: se crea una aprobación de tipo `respuesta` y el dueño
la aprueba, la corrige (sale su versión, sin volver a llamar al modelo) o la descarta.

### Métricas

`GET /tenants/{id}/metrics?days=30` (permiso `auditoria.ver`) y su par en `/admin` devuelven
mensajes, conversaciones, derivaciones, aprobaciones, turnos, gasto en LLM, minutos de audio,
intenciones del ruteo y las preguntas que más se repiten. El panel las muestra en `/metricas`.

### Evals

`apps/api/tests/evals/casos.json` tiene 35 casos (clientes y equipo) con lo que el agente tiene
que hacer y lo que no: herramientas que usa o no, palabras que debe o no debe decir y si deriva
a una persona. `make evals` los corre contra Claude real con la clave del `.env` (unos centavos
por corrida). La CI no llama al modelo: sólo valida que los casos estén bien armados.

## Aislamiento entre tenants

- Toda tabla de negocio tiene `tenant_id` y una política de Row Level Security en Postgres.
- La app se conecta con el rol `universia_app`, que no es dueño de las tablas, así que RLS
  siempre aplica. Las migraciones corren con el usuario dueño.
- Cada transacción fija `app.tenant_id`, `app.user_id` y `app.operator` con
  `set_config(..., true)`; duran sólo esa transacción. Sin contexto, una consulta no ve nada.
- `app.operator = on` sólo lo fija el código del panel interno después de verificar que el
  usuario es operador.
- Los tests en `apps/api/tests/test_tenant_isolation.py` intentan leer y escribir datos de
  otro tenant y tienen que fallar.

## Modelo de datos (Fase 0)

| Grupo | Tablas |
| --- | --- |
| Cuentas | `tenants`, `users`, `memberships`, `roles`, `role_permissions` |
| Canales | `channels`, `message_templates` |
| Conversaciones | `contacts`, `conversations`, `messages` |
| Conocimiento | `documents`, `document_chunks` (vector de 1024 dimensiones) |
| Agente | `recipes`, `scheduled_jobs`, `approvals` |
| Planes y cobro | `plans`, `plan_features`, `subscriptions`, `usage_events` |
| Control | `audit_events`, `auth_tokens`, `user_sessions` |

Tablas globales, sin RLS: `tenants`, `users`, `roles`, `role_permissions`, `plans`,
`plan_features`, `auth_tokens`, `user_sessions`.

## Planes y entitlements

Los planes y sus límites viven en `plans` y `plan_features` (se cargan en la migración 0002).
El servicio `app/domains/entitlements` responde si un tenant puede usar una feature y cuánto
le queda en el período, contando `usage_events` desde el lunes 00:00 en la zona horaria del
tenant. Una suscripción morosa sigue funcionando hasta `grace_until`.

| Plan | Features |
| --- | --- |
| base | whatsapp.atencion, asistente.personal, integraciones |
| pro | base + contenido.redes, redes.respuestas, ads.gestion, web.sitio, video.edicion (5 por semana, 120 s máx.) |
| ilimitado | pro sin cupo semanal de video (uso razonable: 40 por semana, configurable) |

## Permisos

Catálogo en `app/domains/permissions/catalog.py`, copiado a `role_permissions` por la
migración. Cada membresía puede sumar (`extra_permissions`) o quitar (`denied_permissions`)
permisos. Un empleado, por defecto, no ve finanzas ni auditoría.
