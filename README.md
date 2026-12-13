# Equipo 04 — Agente Auditor (AG-AUD)

Servicio HTTP/JSON genérico e independiente de la industria que implementa el **Agente Auditor (`AG-AUD`)** bajo el contrato de interoperabilidad JSON v1.0 (Sección 01).

- **Stack:** Python 3.12 + FastAPI + Pydantic v2 + JSON Schema (`jsonschema`) + PostgreSQL (Neon / Supabase) con respaldo SQLite local + OpenRouter / Gemini opcional.
- **Versión del agente:** `1.0.0` (contrato `1.0`).
- **Tiempo estimado de respuesta (para configurar timeout en AG-ORQ):** `< 200 ms` en modo determinista; `3–8 s` con revisión semántica LLM activa (timeout recomendado en orquestador: `25 s`, alineado con `AUDITOR_AI_TIMEOUT_SECONDS=20`).

---

## Documentación y entregables

- **Ficha técnica del agente (`INPUT -> PROCESS -> DATA -> OUTPUT -> NEXT AGENT`):** [`docs/ficha_tecnica_ag_aud.md`](docs/ficha_tecnica_ag_aud.md)
- **Matriz de pruebas (15 casos):** [`docs/matriz_pruebas.md`](docs/matriz_pruebas.md) y [`docs/matriz_pruebas.csv`](docs/matriz_pruebas.csv)
- **Esquemas JSON Schema v1.0:** [`schemas/request.schema.json`](schemas/request.schema.json) y [`schemas/response.schema.json`](schemas/response.schema.json)
- **Scripts SQL (Neon / PostgreSQL):** [`db/schema.sql`](db/schema.sql), [`db/seed.sql`](db/seed.sql) y [`db/queries.sql`](db/queries.sql)
- **Despliegue Render (Docker):** [`Dockerfile`](Dockerfile) y [`render.yaml`](render.yaml)
- **Documentación previa de arquitectura:** [`docs/agents/auditor-agente.md`](docs/agents/auditor-agente.md) y [`docs/overview/project_general_overview.md`](docs/overview/project_general_overview.md)

---

## Rutas expuestas

Todas las rutas de invocación y verificación responden **siempre HTTP 200** con el sobre JSON v1.0 en `snake_case` y fechas ISO 8601 con zona horaria **`-04:00`**.

| Método | Ruta oficial | Alias | Descripción |
| --- | --- | --- | --- |
| `POST` | `/webhook/ag-aud/invoke` | `/invoke` | Ejecuta la auditoría completa (validación JSON Schema, idempotencia, rúbrica en BD, 7 checks deterministas, revisión semántica LLM opcional, firma y traza). |
| `GET` | `/webhook/ag-aud/health` | `/health` | Chequeo de vida **sin consultar la BD** (seguro para pings de UptimeRobot cada 5 min sin consumir horas de cómputo en Neon gratis). |
| `POST` | `/webhook/ag-aud/verify` | `/verify` | Endpoint de verificación para `AG-PUB`: valida `approval_id`, recalcula `content_hash` y comprueba la firma HMAC antes de publicar en Instagram. |
| `GET` | `/webhook/ag-aud/traces/{execution_id}` | — | Consulta de trazas persistidas para reconstruir una ejecución durante la defensa. |
| `POST` | `/webhook/ag-aud-mock/invoke` | — | Simulador sin estado para pruebas de integración de la sección; soporta `mock_scenario`. |
| `GET` | `/webhook/ag-aud-mock/health` | — | Chequeo de vida del simulador mock (sin BD). |

---

## Reglas clave del contrato implementadas

1. **HTTP 200 siempre:** ante JSON malformado, violaciones de esquema o errores internos/LLM, responde HTTP 200 con `status: "failed"` y `error: { code, message, retryable }`.
2. **Validación con JSON Schema:** toda solicitud entrante se valida contra `schemas/request.schema.json` y Pydantic; toda respuesta saliente se valida contra `schemas/response.schema.json`.
3. **Veredicto decidido por código (fail-closed):** el LLM nunca decide `APROBADO`/`RECHAZADO` ni puede revertir una falla determinista. Las 7 verificaciones son:
   1. Ortografía, Gramática y Claridad
   2. Coherencia Texto–Imagen–Idea
   3. Veracidad de Datos Comercial (precios, porcentajes, fechas, vigencias, disponibilidad en catálogo, `facts_used` vs `context_pack.facts`, `texto_en_imagen`)
   4. Alineación Estratégica y Audiencia
   5. Voz, Tono y Reglas de Marca (incluye términos prohibidos de la rúbrica del perfil en BD)
   6. Riesgo, Afirmaciones Prohibidas y Defensa contra Prompt Injection
   7. Límites Técnicos de Instagram (≤2200 caracteres, ≤30 hashtags válidos, `asset_url` HTTPS y formato compatible)
4. **Fórmula canónica de `content_hash` (alineada con `AG-PUB`):** `sha256:` + `SHA-256` del JSON canónico `{"alt_text": ..., "asset_url": ..., "caption": ...}` normalizado (Unicode NFC, `CRLF/CR -> LF`, sin espacios finales por línea, sin espacios externos, `sort_keys=True`, `separators=(",", ":")`, UTF-8), firmada adicionalmente con `HMAC-SHA256(AUDITOR_SIGNING_KEY, content_hash)`. Verificada bit a bit contra `POST https://ag-pub.onrender.com/v1/tools/content-hash`.
5. **Idempotencia:** solicitudes repetidas con el mismo `(execution_id, iteration, input_hash)` devuelven la misma respuesta y el mismo `approval_id` sin duplicar filas en BD ni re-invocar al LLM. Los errores transitorios (`status: "failed"`) no se cachean para permitir reintentos del Orquestador.
6. **Manejo de HTTP 429 (OpenRouter / Gemini):** ante límite de tasa devuelve HTTP 200 con `status: "failed"`, `error: { "code": "LLM_ERROR", "retryable": true }`.
7. **Resistencia a prompt injection:** `user_request` y el contenido se tratan estrictamente como datos delimitados en `<untrusted_input>`; las inyecciones en `caption` se rechazan de forma determinista.
8. **Genericidad total:** cero datos, textos o reglas fijas de una industria específica en código, prompts o esquemas SQL.

---

## Instalación y ejecución local

```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Documentación OpenAPI disponible en `http://localhost:8000/docs`.

---

## Variables de entorno

Copie `.env.example` a `.env` (nunca versione `.env` con credenciales reales):

| Variable | Default | Descripción |
| --- | --- | --- |
| `AUDITOR_AI_ENABLED` | `false` | Activa la revisión semántica opcional con LLM. |
| `AUDITOR_AI_PROVIDER` | `auto` | `openrouter`, `gemini` o `auto` (prioriza OpenRouter si existe `OPENROUTER_API_KEY`). |
| `OPENROUTER_API_KEY` | vacío | Clave secreta de OpenRouter (recomendado para modelos gratuitos). |
| `AUDITOR_OPENROUTER_MODEL` | `openrouter/free` | Modelo usado en OpenRouter (`openrouter/free` enruta automáticamente a un modelo gratuito activo). |
| `AI_KEY` | vacío | Clave secreta opcional de Google Gemini. |
| `AUDITOR_AI_MODEL` | `gemini-2.5-flash` | Modelo usado cuando el proveedor es Gemini. |
| `AUDITOR_AI_TIMEOUT_SECONDS` | `20` | Tiempo máximo de espera por llamada al proveedor LLM. |
| `DATABASE_URL` | vacío | Cadena PostgreSQL (Neon o Supabase Session Pooler puerto `5432`). Si está vacía, usa SQLite local. |
| `AUDITOR_DB_AUTO_INIT` | `true` | Crea automáticamente las tablas de `db/schema.sql` al primer acceso a BD. |
| `AUDITOR_SIGNING_KEY` | clave dev | Clave secreta HMAC-SHA256 para `content_signature` (**obligatoria en producción**). |
| `AUDITOR_HASH_SEPARATOR` | `\n` | Separador entre `asset_url` y `caption` para `content_hash`. |
| `AUDITOR_APPROVAL_THRESHOLD` | `85` | Umbral por defecto (0–100) cuando no existe rúbrica en BD para el perfil. |
| `AUDITOR_TRACE_PATH` | `data/audit_trace.jsonl` | Ruta del respaldo JSONL append-only. |
| `PORT` | `8000` | Puerto de escucha (inyectado automáticamente por Render). |

---

## Base de datos (Neon / Supabase)

Para inicializar manualmente el esquema y las rúbricas base genéricas en PostgreSQL:

```bash
psql "$DATABASE_URL" -f db/schema.sql
psql "$DATABASE_URL" -f db/seed.sql
```

> **Nota operativa sobre Neon gratis:** `GET /webhook/ag-aud/health` y `GET /webhook/ag-aud-mock/health` **no consultan la BD**, por lo que UptimeRobot puede mantener Render activo sin impedir que Neon entre en suspensión. Como alternativa 24/7 sin límite de horas activas, puede usarse Supabase gratis mediante el Session Pooler (puerto `5432`).

---

## Despliegue en Render (Docker)

1. Conectar el repositorio en Render como **Web Service** con runtime **Docker** (o usar [`render.yaml`](render.yaml)).
2. Configurar `Health Check Path` en `/webhook/ag-aud/health`.
3. Definir en el panel de Render las variables secretas: `OPENROUTER_API_KEY`, `DATABASE_URL`, `AUDITOR_SIGNING_KEY` y `AUDITOR_AI_ENABLED=true`.

Prueba local con Docker:

```bash
docker build -t equipo-4-ag-aud .
docker run --rm -p 8000:8000 --env-file .env equipo-4-ag-aud
```

---

## Ejemplos de uso (`curl`)

### 1. Health check (sin BD)
```bash
curl -s http://127.0.0.1:8000/webhook/ag-aud/health
```

### 2. Invocación real
```bash
curl -s -X POST http://127.0.0.1:8000/webhook/ag-aud/invoke \
  -H "Content-Type: application/json" \
  --data @examples/payload.json
```

### 3. Verificación por `AG-PUB`
```bash
curl -s -X POST http://127.0.0.1:8000/webhook/ag-aud/verify \
  -H "Content-Type: application/json" \
  -d '{
    "approval_id": "APP-20261111-1234abcd",
    "asset_url": "https://cdn.example.com/posts/liquidacion.jpg",
    "caption": "¡Este fin de semana tu rutina se renueva! 20% OFF en ropa deportiva. Visita la tienda.",
    "content_hash": "<content_hash_recibido>"
  }'
```

### 4. Simulador mock con `mock_scenario`
Escenarios soportados: `approved` (default), `rejected` / `rejected_cop`, `rejected_bor`, `rejected_est`, `failed_llm` / `429`, `failed_timeout`, `failed_input`, `failed_data_not_found`.

```bash
curl -s -X POST "http://127.0.0.1:8000/webhook/ag-aud-mock/invoke?mock_scenario=rejected_cop" \
  -H "Content-Type: application/json" \
  --data @examples/payload.json
```

---

## Ejecución de pruebas

```bash
# Suite completa (unitarias + contrato + endurecimiento + BD + mock + matriz E2E)
python -m pytest

# Matriz oficial de 15 casos E2E
python -m pytest -v tests/test_matrix_e2e.py
```

Las pruebas son 100% herméticas: desactivan llamadas externas de red/IA y aíslan archivos SQLite/JSONL en directorios temporales.
