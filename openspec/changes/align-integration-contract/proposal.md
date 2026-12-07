# Proposal

## Why

El núcleo del AG-AUD ya funciona (siete controles, score, veredicto, firma y traza), pero el servicio no cumple el contrato operativo de integración de `prompt.md`: expone rutas distintas a las pactadas, devuelve 422/500 en lugar de un sobre HTTP 200, no soporta `needs_info` ni `failed/LLM_ERROR`, usa UTC en vez de `-04:00` y no tiene evidencia de despliegue ni de persistencia. Sin estos ajustes el orquestador recibirá 404, errores de validación o respuestas fuera de contrato.

## What Changes

- Mantener FastAPI (la línea 21 de `prompt.md` permite otro stack si se respeta el contrato) y publicar las rutas canónicas `GET /webhook/ag-aud/health`, `POST /webhook/ag-aud/invoke` y `POST /webhook/ag-aud-mock/invoke`, conservando `/health` y `/invoke` como alias retrocompatibles.
- Implementar un mock determinista en línea que devuelva los cuatro escenarios (`completed`, `rejected`, `failed`, `needs_info`) sin ejecutar controles, IA ni base de datos.
- Garantizar HTTP 200 con el sobre del contrato en toda invocación: errores de validación, cuerpos no JSON, errores internos y fallos de traza se convierten en `failed` o `needs_info`; solo los errores de infraestructura previos al proceso pueden quedar fuera.
- Ampliar el sobre con `status: "needs_info"` y `output.missing_info`, y con `status: "failed"` que incluye `error.code` (`LLM_ERROR`, `INVALID_REQUEST`, `INTERNAL_ERROR`) y `error.retryable`.
- Cambiar la política de fallo de IA a estricta por defecto cuando la IA está habilitada: un 429, timeout o respuesta inválida produce `failed/LLM_ERROR` con `retryable: true`; el fallback determinista queda como modo explícito de desarrollo.
- Generar `started_at`, `finished_at`, `approval_id` y la traza con offset fijo `-04:00`.
- Persistir la traza en PostgreSQL (Supabase Session Pooler recomendado; Neon opcional) con respaldo JSONL local, sin que un fallo de persistencia rompa la respuesta, y mantener `/health` sin consultar la base de datos.
- Eliminar la clave de firma hardcodeada: en producción `AUDITOR_SIGNING_KEY` es obligatoria y el arranque falla si falta; en desarrollo se usa una clave efímera aleatoria.
- Formalizar la fórmula `content_hash` v1 con vectores de prueba y un documento de acuerdo para AG-PUB.
- Añadir Dockerfile, blueprint de Render con lectura de `$PORT`, ejemplos de respuesta, ficha de registro con versión/URL/latencia y un script de medición p50/p95.
- **BREAKING** para consumidores que dependían de 422: la validación inválida ahora devuelve HTTP 200 con `status: "failed"` o `status: "needs_info"`.

## Capabilities

### New Capabilities

<!-- Ninguna: todos los cambios son comportamiento del servicio existente. -->

### Modified Capabilities

- `auditor-api`: rutas de integración y mock, sobre HTTP 200 universal, estados `needs_info`/`failed`, error retryable, timestamps `-04:00`, traza persistente, configuración segura, latencia y contrato de `content_hash`.

## Impact

- Código: `app/main.py`, `app/models.py`, `app/service.py`, `app/config.py`, `app/trace.py`, `app/signing.py`; nuevos módulos de contrato, errores, rutas y almacenamiento; `tests/` actualizados.
- API: nuevas rutas canónicas y mock; `/health` y `/invoke` se mantienen como alias. Cambia el comportamiento de errores (200 en lugar de 422/500) y se añaden `output.missing_info`, `error.retryable` y `latency_ms` en traza.
- Configuración: `AUDITOR_ENV`, `AUDITOR_SIGNING_KEY` obligatoria en producción, `AUDITOR_DATABASE_URL`, `AUDITOR_TRACE_BACKEND`, `AUDITOR_AI_FAILURE_POLICY`, `AUDITOR_MOCK_ENABLED`, `AUDITOR_ALLOW_EPHEMERAL_TRACE`.
- Dependencias: controlador PostgreSQL (`psycopg` + pool) y cliente HTTP de pruebas; no se añade n8n.
- Infraestructura: `Dockerfile`, `render.yaml`, `.dockerignore`, migración SQL, ejemplos JSON, documentación de entrega y UptimeRobot externo.
- Datos: nueva tabla `audit_trace` con payloads JSONB, estado, error, timestamps y latencia.
- Compatibilidad: los consumidores actuales de `/invoke` siguen funcionando; los que esperaban 422 deben adaptarse al sobre 200.
