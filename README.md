# Universia Automatización WSP

[![CI](https://github.com/lorenzo00005/universia-automatizaci-n-wsp/actions/workflows/ci.yml/badge.svg)](https://github.com/lorenzo00005/universia-automatizaci-n-wsp/actions/workflows/ci.yml)

Un empleado IA para pymes que vive adentro de WhatsApp. El dueño y su equipo le escriben como a
cualquier contacto (texto, audios, fotos, PDFs) y el asistente atiende a los clientes, ordena la
agenda y las cuentas, aprende tareas que se repiten y, en los planes más altos, se encarga del
contenido, los videos, los anuncios y la web del negocio.

> **Estado actual:** Fase 0 (Fundaciones) terminada. Hay monorepo, base multi-tenant con
> aislamiento por RLS, login del panel por magic link, worker, n8n y CI. WhatsApp y el agente
> llegan en la Fase 1.
>
> **Alcance por ahora:** solo prueba local con Docker. No hace falta dominio, VPS ni cuenta de
> Meta: para probar conversaciones se va a usar un simulador de WhatsApp (Fase 1).

## Índice

- [Qué hace](#qué-hace)
- [Planes](#planes)
- [Stack](#stack)
- [Levantarlo en tu máquina](#levantarlo-en-tu-máquina)
- [Comandos útiles](#comandos-útiles)
- [Tests y calidad](#tests-y-calidad)
- [Estructura del repo](#estructura-del-repo)
- [Reglas del producto](#reglas-del-producto)
- [Hoja de ruta](#hoja-de-ruta)
- [Documentación](#documentación)

## Qué hace

- **Atiende a los clientes** por WhatsApp: responde preguntas con la info del negocio, da turnos,
  informa horarios y deriva a una persona cuando hace falta.
- **Es el asistente del dueño:** agenda, gastos e ingresos, recordatorios y resúmenes, todo
  pidiéndolo por chat o por audio.
- **Aprende tareas:** lo que el dueño le explica una vez queda guardado como receta y se puede
  programar.
- **Se conecta con otras herramientas** (Google Calendar, Sheets y lo que se arme en n8n).
- **En los planes Pro e Ilimitado:** edita videos, arma y publica contenido en redes, contesta
  comentarios y DMs, gestiona anuncios y mantiene la web del negocio, todo desde WhatsApp.

## Planes

Los planes y sus límites viven en la base de datos (`plans`, `plan_features`), no en el código.
Un servicio de entitlements decide qué puede usar cada negocio, así que cambiar un precio o un
límite no requiere tocar código.

| Plan | USD/mes | Incluye |
| --- | --- | --- |
| **Base** | 50 | Atención 360° por WhatsApp, asistente personal (agenda y finanzas), integraciones |
| **Pro** | 100 | Todo lo de Base + 5 videos por semana (hasta 2 min), contenido y publicación en redes, respuesta a comentarios y DMs, anuncios, web editable por WhatsApp |
| **Ilimitado** | 200 | Todo lo de Pro, sin límite semanal de videos (con un uso razonable configurable) |

Cobro previsto: Mercado Pago en pesos y Stripe en dólares (Fase 2).

## Stack

| Pieza | Tecnología |
| --- | --- |
| API | FastAPI, SQLAlchemy 2, Alembic (Python 3.12, `uv`) |
| Base de datos | Postgres 16 + pgvector, con Row Level Security por negocio |
| Cola y jobs | Redis + worker con arq |
| Panel | Next.js (App Router) + Tailwind (`pnpm`) |
| Integraciones | n8n self-hosted |
| Archivos | S3 compatible: SeaweedFS en local, Cloudflare R2 en producción |
| Proxy y HTTPS | Caddy |
| Mails en desarrollo | Mailpit |
| WhatsApp | WhatsApp Cloud API oficial (Fase 1) |
| IA | Claude con tool use: Sonnet para el agente, Haiku para el ruteo (Fase 1) |
| Todo junto | Docker Compose + Makefile |

El detalle con diagramas está en [docs/arquitectura.md](docs/arquitectura.md).

## Levantarlo en tu máquina

### Requisitos

- Docker con Compose v2 (Docker Desktop en Mac o Windows sirve)
- `make` y `openssl`
- Los puertos 80, 5432, 6379, 5678, 8025 y 8333 libres

### Primera vez

```bash
git clone https://github.com/lorenzo00005/universia-automatizaci-n-wsp.git
cd universia-automatizaci-n-wsp

make dev    # crea el .env con claves nuevas y levanta todos los servicios
make seed   # crea un operador interno y un negocio de ejemplo
```

`make dev` copia `.env.example` a `.env` y genera las claves de cifrado. Si ya tenés un `.env`,
no lo pisa. La primera vez tarda unos minutos porque construye las imágenes.

### Entrar al panel

1. Abrí http://localhost/login y pedí el link de acceso con `operador@example.com`.
2. Abrí la bandeja de mails de desarrollo en http://localhost:8025, entrá al mail y tocá el link.
3. Vas a ver tus negocios y el **Panel interno**, donde se dan de alta negocios a mano.

`make seed` también crea el negocio "Peluquería Demo" con dos usuarios para probar permisos:
`duenio@example.com` (dueña) y `empleado@example.com` (empleado). Entrá con cada uno para ver
qué cambia según el rol.

### Qué queda corriendo

| Servicio | URL |
| --- | --- |
| Panel | http://localhost |
| API (a través de Caddy) | http://localhost/api/health |
| Documentación de la API (Swagger) | http://localhost/api/docs |
| Bandeja de mails (Mailpit) | http://localhost:8025 |
| n8n | http://localhost:5678 |
| S3 local (SeaweedFS) | http://localhost:8333 |

Postgres (`localhost:5432`) y Redis (`localhost:6379`) quedan expuestos solo en tu máquina, por
si querés conectarte con un cliente.

### Configuración

Todas las variables están explicadas en [`.env.example`](.env.example). Para la prueba local no
hace falta tocar nada. `ANTHROPIC_API_KEY` se va a necesitar recién en la Fase 1.

## Comandos útiles

```bash
make help      # lista todos los comandos
make logs      # sigue los logs de la API y el worker
make migrate   # corre las migraciones pendientes
make down      # apaga todo (los datos quedan)
make reset     # apaga todo y BORRA los datos
make key       # genera una clave Fernet suelta
```

### Algo no anda

- **El puerto 80 está ocupado:** apagá lo que lo esté usando (otro servidor web, otro compose) y
  corré `make dev` de nuevo.
- **No llega el mail de login:** mirá en http://localhost:8025. En local nunca sale un mail real.
- **Quiero empezar de cero:** `make reset && make dev && make seed`.
- **Ver qué pasa adentro:** `docker compose ps` y `docker compose logs -f <servicio>`.

## Tests y calidad

```bash
make test   # levanta Postgres y Redis del compose y corre pytest
make lint   # ruff + mypy en la API, eslint + tsc en el panel
```

Los tests cubren, entre otras cosas, que un negocio no pueda ver datos de otro, los permisos por
rol, los entitlements de cada plan y el login. La CI de GitHub Actions corre lint, tipos y tests
en cada PR.

### Desarrollar sin Docker

Con Postgres y Redis del compose levantados:

```bash
# API
cd apps/api && uv sync && uv run uvicorn app.main:app --reload

# Panel (reenvía /api a localhost:8000)
cd apps/dashboard && pnpm install && pnpm dev
```

## Estructura del repo

```
apps/
  api/              FastAPI + SQLAlchemy 2 + Alembic
    app/domains/    un módulo por dominio: auth, tenants, permissions,
                    entitlements, audit, admin, health
    app/worker/     código del worker (arq)
    alembic/        migraciones
    tests/          pytest
  worker/           Dockerfile del worker (usa el código de apps/api)
  dashboard/        Next.js (App Router) + Tailwind
n8n/workflows/      workflows de n8n versionados como JSON
infra/              Caddyfile y script inicial de Postgres
docs/               arquitectura, ADRs y notas del modelo de negocio
.github/workflows/  CI
docker-compose.yml  todos los servicios
Makefile            comandos de todos los días
```

## Reglas del producto

Estas reglas guían todo el desarrollo y no se negocian:

- **El dueño aprueba lo sensible.** Precios no publicados, descuentos, reembolsos, gasto de plata,
  publicaciones y envíos masivos generan un pedido de aprobación por WhatsApp y no se ejecutan
  sin el OK.
- **Cada uno ve lo suyo.** Permisos por rol: un vendedor no ve las finanzas.
- **Cada negocio está aislado.** Row Level Security en Postgres y tests que intentan cruzar datos
  entre negocios.
- **El agente no inventa.** Si un precio, stock o política no está cargado, pregunta o deriva.
- **Todo queda registrado.** Cada acción del agente se audita: quién la pidió, qué herramienta usó,
  con qué datos y quién la aprobó.

## Hoja de ruta

| Fase | Qué trae | Estado |
| --- | --- | --- |
| 0 | Fundaciones: monorepo, Docker, modelo de datos, login, CI | ✅ Terminada |
| 1 | MVP del plan Base: WhatsApp, agente con herramientas, audios, comprobantes, aprobaciones, simulador local, evals | 🚧 En curso |
| 2 | Cobro con Mercado Pago y Stripe, entitlements aplicados, landing | Pendiente |
| 3 | Plan Pro: redes, contenido y publicación, comentarios y DMs | Pendiente |
| 4 | Plan Pro: edición de video con revisión humana | Pendiente |
| 5 | Plan Pro: anuncios con Meta Marketing API | Pendiente |
| 6 | Plan Pro: web del negocio editable por WhatsApp | Pendiente |
| 7 | Escala y extras: voz clonada, prospección, integraciones de LatAm | Pendiente |

Cada fase cierra con tests en verde, `docker compose up` funcionando de cero, este README
actualizado y la lista de qué hay que configurar (cuentas, claves, aprobaciones de Meta).

## Documentación

- [docs/arquitectura.md](docs/arquitectura.md): componentes y flujo de un mensaje, con diagramas.
- [docs/adr/](docs/adr/): decisiones de arquitectura (línea interna compartida, aislamiento con
  RLS, arq y SeaweedFS).
- [apps/worker/README.md](apps/worker/README.md): cómo está armado el worker.
