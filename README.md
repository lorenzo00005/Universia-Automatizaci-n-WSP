<p align="center">
  <img src="docs/img/hero.png" alt="Universia: tu próximo empleado ya está en WhatsApp" width="100%">
</p>

<p align="center">
  <b>Un asistente con IA que atiende a tus clientes, te ordena el día y aprende tu forma de trabajar.<br>
  Todo desde el WhatsApp que ya usás.</b>
</p>

<p align="center">
  <a href="#planes">Planes</a> ·
  <a href="#cómo-arrancás">Cómo arrancás</a> ·
  <a href="#capturas-reales">Capturas reales</a> ·
  <a href="#el-panel">El panel</a> ·
  <a href="#para-desarrolladores">Para desarrolladores</a> ·
  <a href="#hoja-de-ruta">Hoja de ruta</a>
</p>

<p align="center">
  <a href="https://github.com/lorenzo00005/universia-automatizaci-n-wsp/actions/workflows/ci.yml"><img src="https://github.com/lorenzo00005/universia-automatizaci-n-wsp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/estado-Fase%201%20en%20curso-3ee0a1" alt="Estado">
</p>

---

## Así se ve en WhatsApp

No hay que instalar nada ni aprender un sistema nuevo. Tus clientes le escriben al número del
negocio, y vos le hablás al asistente como a cualquier contacto: con texto, audios, fotos o PDFs.

<p align="center">
  <img src="docs/img/trio.png" alt="Tres conversaciones de ejemplo: un cliente pide turno, el dueño carga un gasto por foto y aprueba un descuento" width="100%">
</p>

| | Qué hace por vos |
| --- | --- |
| 💬 **Atención 360°** | Responde preguntas con la info de tu negocio, da y reprograma turnos, y te deriva lo que no sabe. |
| 📅 **Agenda** | Te arma el día, te recuerda lo importante y se sincroniza con Google Calendar. |
| 🧾 **Finanzas** | Le mandás la foto del ticket o un audio y lo anota. Te dice cómo venís en el mes. |
| 🔁 **Tareas que aprende** | Le explicás algo una vez ("todos los lunes mandame el resumen") y lo hace solo. |
| 👥 **Tu equipo** | Todos usan el mismo asistente y cada uno ve solo lo que le toca. |
| ✅ **Vos aprobás** | Precios, descuentos, gastos y publicaciones no salen sin tu OK. |

## Planes

<p align="center">
  <img src="docs/img/planes.png" alt="Planes Base, Pro e Ilimitado" width="100%">
</p>

Los planes y sus límites se configuran en la base de datos, no en el código: cambiar lo que
incluye cada plan o el cupo de videos no requiere un deploy.

## Cómo arrancás

<p align="center">
  <img src="docs/img/pasos.png" alt="Tres pasos: charlamos, lo configuramos y lo ajustamos con uso real" width="100%">
</p>

## Capturas reales

Estas pantallas son del programa funcionando hoy en local (rama de la Fase 1, con el simulador).
El asistente ya responde con Claude cuando cargás `ANTHROPIC_API_KEY` en tu `.env`; sin clave,
avisa al cliente y le pasa la charla a una persona (es lo que muestran estas capturas).

**1. Entrás con tu email y te llega un link** (en local, a la bandeja de Mailpit).

<p align="center">
  <img src="docs/img/capturas/login.png" alt="Pantalla de login" width="48%">
  <img src="docs/img/capturas/mailpit.png" alt="Mail con el link de acceso en Mailpit" width="48%">
</p>

**2. Ves tus negocios y tu rol.** El operador interno da de alta negocios desde el panel interno.

<p align="center">
  <img src="docs/img/capturas/inicio.png" alt="Inicio con los negocios del usuario" width="48%">
  <img src="docs/img/capturas/admin.png" alt="Panel interno con la lista de negocios" width="48%">
</p>

**3. Probás WhatsApp sin Meta con el simulador.** Escribís como cliente a la línea del negocio o
como alguien del equipo a la línea del asistente.

<p align="center">
  <img src="docs/img/capturas/simulador-cliente.png" alt="Simulador: un cliente escribe a la línea del negocio" width="100%">
</p>

**4. Tomás la conversación cuando querés.** Con "Tomar la conversación" el asistente deja de
responder y la sigue una persona. Con "Devolver al asistente" vuelve a contestar él.

<p align="center">
  <img src="docs/img/capturas/simulador-handoff.png" alt="Simulador con la conversación tomada por una persona" width="48%">
  <img src="docs/img/capturas/simulador-interno.png" alt="Simulador: el dueño le escribe al asistente" width="48%">
</p>

## El panel

WhatsApp es el lugar donde se trabaja. El panel web es para mirar números, aprobar pendientes y
configurar el equipo.

<p align="center">
  <img src="docs/img/panel.png" alt="Maqueta del panel con métricas, aprobaciones pendientes y últimas conversaciones" width="100%">
</p>

> Las imágenes de arriba (portada, chats, planes y este panel) son **maquetas de cómo va a
> quedar el producto**, con datos de ejemplo. Lo que ya funciona está en
> [Capturas reales](#capturas-reales). Las fuentes de las maquetas están en
> [docs/img/fuente/](docs/img/fuente/).

## Reglas que no se negocian

- **El dueño aprueba lo sensible:** precios no publicados, descuentos, reembolsos, gasto de plata,
  publicaciones y envíos masivos.
- **El asistente no inventa:** si un precio, stock o política no está cargado, pregunta o deriva.
- **Cada negocio está aislado:** Row Level Security en Postgres y tests que intentan cruzar datos.
- **Todo queda registrado:** quién pidió qué, qué herramienta se usó y quién lo aprobó.

---

## Para desarrolladores

> **Alcance actual:** solo prueba local con Docker. No hace falta dominio, VPS ni cuenta de Meta;
> las conversaciones se van a probar con un simulador de WhatsApp (Fase 1).

### Levantarlo en 2 comandos

Necesitás Docker con Compose v2, `make` y `openssl`, y los puertos 80, 5432, 6379, 5678, 8025 y
8333 libres.

```bash
make dev    # crea el .env con claves nuevas y levanta todo
make seed   # crea un operador interno y un negocio de ejemplo
```

Después:

1. Abrí http://localhost/login y pedí el link con `operador@example.com`.
2. Abrí la bandeja de mails en http://localhost:8025 y tocá el link.
3. Entrás al panel. El negocio de ejemplo "Peluquería Demo" también tiene a
   `duenio@example.com` (dueña) y `empleado@example.com` (empleado) para probar los permisos.

#### Simulador de WhatsApp

Con `duenio@example.com` (la dueña del negocio de ejemplo) entrá a **Simulador**:

- **Soy un cliente:** escribís a la línea del negocio como un cliente, con el teléfono y el
  nombre que quieras. Podés **tomar la conversación** para que el asistente deje de responder.
- **Soy del equipo:** escribís vos a la línea del asistente.

También desde la consola, sin worker:

```bash
docker compose run --rm migrate python -m app.simulator_cli --negocio negocio-demo "¿Abren el sábado?"
```

| Servicio | URL |
| --- | --- |
| Panel | http://localhost |
| API | http://localhost/api/health |
| Documentación de la API | http://localhost/api/docs |
| Bandeja de mails (Mailpit) | http://localhost:8025 |
| n8n | http://localhost:5678 |
| S3 local (SeaweedFS) | http://localhost:8333 |

<details>
<summary><b>Comandos, tests y problemas comunes</b></summary>

```bash
make help      # lista todos los comandos
make logs      # logs de la API y el worker
make migrate   # corre las migraciones
make test      # pytest contra el Postgres y Redis del compose
make evals     # 35 casos contra Claude real (necesita ANTHROPIC_API_KEY en el .env)
make lint      # ruff + mypy en la API, eslint + tsc en el panel
make down      # apaga todo (los datos quedan)
make reset     # apaga todo y BORRA los datos
```

- **Puerto 80 ocupado:** apagá lo que lo use y corré `make dev` de nuevo.
- **No llega el mail:** en local todo cae en http://localhost:8025.
- **Empezar de cero:** `make reset && make dev && make seed`.

Sin Docker (con Postgres y Redis del compose levantados):

```bash
cd apps/api && uv sync && uv run uvicorn app.main:app --reload
cd apps/dashboard && pnpm install && pnpm dev
```

Todas las variables están explicadas en [`.env.example`](.env.example). `ANTHROPIC_API_KEY` se usa
desde la Fase 1.

</details>

<details>
<summary><b>Stack</b></summary>

| Pieza | Tecnología |
| --- | --- |
| API | FastAPI, SQLAlchemy 2, Alembic (Python 3.12, `uv`) |
| Base de datos | Postgres 16 + pgvector, con Row Level Security |
| Cola | Redis + worker con arq |
| Panel | Next.js (App Router) + Tailwind |
| Integraciones | n8n self-hosted |
| Archivos | SeaweedFS en local, Cloudflare R2 en producción |
| Proxy | Caddy |
| WhatsApp | WhatsApp Cloud API oficial |
| IA | Claude con tool use: Sonnet para el agente, Haiku para el ruteo |
| Cobros | Mercado Pago (ARS) y Stripe (USD) |

Arquitectura y diagramas en [docs/arquitectura.md](docs/arquitectura.md). Decisiones en
[docs/adr/](docs/adr/).

</details>

<details>
<summary><b>Estructura del repo</b></summary>

```
apps/api/           FastAPI: dominios en app/domains/, worker en app/worker/, tests/
apps/worker/        Dockerfile del worker (usa el código de apps/api)
apps/dashboard/     Next.js + Tailwind
n8n/workflows/      workflows de n8n versionados como JSON
infra/              Caddyfile y script inicial de Postgres
docs/               arquitectura, ADRs e imágenes de este README
```

</details>

## Hoja de ruta

| Fase | Qué trae | Estado |
| --- | --- | --- |
| 0 | Fundaciones: monorepo, Docker, modelo de datos, login, CI | ✅ |
| 1 | Plan Base: WhatsApp, agente, audios, comprobantes, aprobaciones, simulador | 🚧 |
| 2 | Cobros con Mercado Pago y Stripe, landing | ⏳ |
| 3 | Redes: contenido, publicación, comentarios y DMs | ⏳ |
| 4 | Edición de video con revisión humana | ⏳ |
| 5 | Anuncios | ⏳ |
| 6 | Web del negocio editable por WhatsApp | ⏳ |
| 7 | Voz propia, prospección, integraciones de LatAm | ⏳ |
