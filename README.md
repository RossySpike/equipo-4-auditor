# Equipo 04 - Agente Auditor (AG-AUD)

Servicio FastAPI del **Agente Auditor (AG-AUD)** del Retail Content Factory.
Implementa el contrato JSON v1.0, las rutas de integración acordadas con el
equipo orquestador, el mock en línea y el ciclo de auditoría determinista con
revisión semántica opcional.

## Documentación

- [Visión general y contrato JSON v1.0](docs/overview/project_general_overview.md)
- [Especificación del agente](docs/agents/auditor-agente.md)
- [Matriz de estados del sobre](docs/contracts/envelope-statuses.md)
- [Acuerdo `content_hash` v1 con AG-PUB](docs/contracts/content-hash-v1.md)
- [Persistencia de traza](docs/operations/trace-persistence.md)
- [Despliegue en Render](docs/operations/render-deployment.md)
- [Ficha de registro del agente](docs/entrega/registro-ag-aud.md)
- [Guía de arquitectura y verificación](docs/operations/guia-arquitectura-pruebas.md)

## Instalación y ejecución local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # complete secretos solo en su entorno
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Documentación interactiva: `http://localhost:8000/docs`.

## Rutas

| Método | Ruta | Descripción |
|---|---|---|
| `GET` | `/webhook/ag-aud/health` | Salud estática; no consulta la base |
| `POST` | `/webhook/ag-aud/invoke` | Auditoría canónica |
| `POST` | `/webhook/ag-aud-mock/invoke` | Mock determinista de los cuatro estados |
| `GET` | `/health` | Alias retrocompatible, no publicado en OpenAPI |
| `POST` | `/invoke` | Alias retrocompatible, no publicado en OpenAPI |

Todas las invocaciones responden **HTTP 200** con el sobre del contrato; el
resultado se lee en `status`: `completed`, `rejected`, `needs_info` o `failed`.

## Variables de entorno

| Variable | Default | Descripción |
|---|---|---|
| `AUDITOR_ENV` | `development` | `development`, `test` o `production` |
| `AUDITOR_SIGNING_KEY` | vacío | Secreto HMAC. **Obligatorio en producción**; sin él el arranque falla |
| `AUDITOR_APPROVAL_THRESHOLD` | `85` | Score mínimo (0-100) para aprobar |
| `AUDITOR_TRACE_BACKEND` | `jsonl` | `jsonl`, `postgres` o `both` |
| `AUDITOR_TRACE_PATH` | `data/audit_trace.jsonl` | Respaldo local |
| `AUDITOR_DATABASE_URL` | vacío | PostgreSQL (Supabase Session Pooler o Neon) |
| `AUDITOR_DB_STATEMENT_TIMEOUT_MS` | `2000` | Límite por escritura de traza |
| `AUDITOR_ALLOW_EPHEMERAL_TRACE` | `false` | Permite producción sin PostgreSQL |
| `AUDITOR_MOCK_ENABLED` | `false` | Publica el mock en línea |
| `AUDITOR_AI_ENABLED` | `false` | Activa la revisión semántica con IA |
| `AUDITOR_AI_MODEL` | `gemini-2.5-flash` | Modelo de IA |
| `AUDITOR_AI_TIMEOUT_SECONDS` | `20` | Timeout de la llamada al proveedor |
| `AUDITOR_AI_FAILURE_POLICY` | `fail` | `fail` → `failed/LLM_ERROR`; `fallback` es opt-in |
| `AI_KEY` | vacío | Credencial del proveedor de IA (secreta) |

Las variables del proceso prevalecen sobre `.env`. Nunca versione `.env` ni
credenciales. En desarrollo, si falta `AUDITOR_SIGNING_KEY`, se usa una clave
efímera aleatoria por proceso (nunca una clave literal en el código).

## Invocación de auditoría

```bash
curl -X POST http://localhost:8000/webhook/ag-aud/invoke \
  -H "Content-Type: application/json" \
  --data @examples/payload.json
```

La respuesta contiene:

- `status` y `output.veredicto`/`output.score`.
- `output.checks[]`: los siete controles en orden, con `PASSED`/`FAILED`.
- `output.hallazgos[]` y `output.return_to` (`AG-EST` → `AG-BOR` → `AG-COP`).
- `output.approval_id`, `output.content_hash` y `output.content_signature`
  solo en aprobaciones.
- `output.missing_info[]` cuando faltan datos de negocio (`needs_info`).
- `error.code` (`INVALID_REQUEST`, `LLM_ERROR`, `INTERNAL_ERROR`) y
  `error.retryable` en fallos.
- `data_sources[]`, `warnings[]` y timestamps ISO con offset `-04:00`.

El `content_hash` v1 es
`SHA-256(asset_url + "\n" + caption + "\n" + ",".join(hashtags))`; la firma es
`HMAC-SHA256(AUDITOR_SIGNING_KEY, content_hash)`. La fórmula exacta y los
vectores están en [docs/contracts/content-hash-v1.md](docs/contracts/content-hash-v1.md).

## Mock de integración

```bash
curl -s -X POST 'http://localhost:8000/webhook/ag-aud-mock/invoke?scenario=completed'
curl -s -X POST 'http://localhost:8000/webhook/ag-aud-mock/invoke?scenario=rejected'
curl -s -X POST 'http://localhost:8000/webhook/ag-aud-mock/invoke?scenario=failed'
curl -s -X POST 'http://localhost:8000/webhook/ag-aud-mock/invoke?scenario=needs_info'
```

También acepta `{"scenario": "..."}` o `{"mock_scenario": "..."}` en el cuerpo,
hace eco de `execution_id` y responde `Cache-Control: no-store`. No ejecuta
controles, IA, firma ni traza.

## Revisión opcional con IA

La auditoría determinista es la base y funciona sin red ni credenciales. Con
`AUDITOR_AI_ENABLED=true` y `AI_KEY`, la IA revisa los cinco criterios
semánticos. La reconciliación es *fail-closed*: la IA puede agregar un fallo,
nunca aprobar lo que el motor determinista rechazó.

Con la política por defecto `AUDITOR_AI_FAILURE_POLICY=fail`, un timeout, 429,
cuota, bloqueo o respuesta inválida produce `failed/LLM_ERROR` con
`retryable=true`; una credencial ausente produce `retryable=false`. El modo
`fallback` (opt-in) conserva la auditoría determinista y añade un warning.

## Traza y persistencia

Cada invocación deja exactamente un registro en la traza configurada
(`POSTGRES`, `JSONL` o ambos). La escritura es *best-effort*: un fallo de
persistencia no cambia la respuesta. `/webhook/ag-aud/health` no consulta la
base de datos. Consulte [docs/operations/trace-persistence.md](docs/operations/trace-persistence.md).

## Pruebas

```bash
python3 -m pytest -q
```

La suite es hermética: no usa red, credenciales reales ni base de datos. El
fixture autouse desactiva la IA y los tests de IA usan dobles.

Prueba E2E local:

```bash
AUDITOR_SIGNING_KEY=demo-key \
AUDITOR_TRACE_PATH=/tmp/auditor_trace.jsonl \
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```bash
curl -sf http://127.0.0.1:8000/webhook/ag-aud/health
curl -sS -o /tmp/response.json -w '%{http_code}\n' \
  -X POST http://127.0.0.1:8000/webhook/ag-aud/invoke \
  -H 'Content-Type: application/json' --data @examples/payload.json
curl -s -X POST 'http://127.0.0.1:8000/webhook/ag-aud-mock/invoke?scenario=failed'
```

## Despliegue

El repositorio incluye `Dockerfile`, `.dockerignore` y `render.yaml` para Render
(plan free, `healthCheckPath: /webhook/ag-aud/health`). El contenedor usa
`$PORT` y un usuario no root. Los secretos se configuran en Render, no en el
repositorio. Pasos completos en
[docs/operations/render-deployment.md](docs/operations/render-deployment.md).

## Estructura

```text
app/
├── main.py        # Ensamblaje: routers, middleware, lifespan, handlers
├── routes.py      # Rutas canónicas, alias, mock y traza por invocación
├── contract.py    # Clasificación y sobres failed/needs_info
├── clock.py       # Reloj fijo -04:00
├── models.py      # Contrato Pydantic y matriz de estados
├── checks.py      # Matriz de 7 verificaciones deterministas
├── gemini.py      # Adaptador de IA, prompt, parseo y reconciliación
├── service.py     # Score, veredicto, routing, firma y política de IA
├── signing.py     # SHA-256, HMAC y approval_id
├── trace.py       # Almacenes JSONL/PostgreSQL y resultado best-effort
└── config.py      # Settings por entorno y guardas de producción
docs/              # Contratos, operaciones y ficha de entrega
examples/          # Payload y respuestas de los cuatro estados
migrations/        # SQL idempotente de audit_trace
scripts/           # init_db.py y benchmark_latency.py
tests/             # Suite de contrato, núcleo, IA, traza y seguridad
```
