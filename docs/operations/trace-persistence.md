# Persistencia de traza — AG-AUD

La traza es **best-effort**: si PostgreSQL falla, AG-AUD devuelve la misma
respuesta y, si está configurado, escribe el respaldo JSONL. El endpoint
`/webhook/ag-aud/health` (y su alias `/health`) **nunca** abre la base de datos,
para no consumir horas de cómputo de Neon con el keep-alive.

## Backends

| `AUDITOR_TRACE_BACKEND` | Comportamiento |
|---|---|
| `jsonl` | Solo archivo local `AUDITOR_TRACE_PATH` |
| `postgres` | Solo PostgreSQL `AUDITOR_DATABASE_URL` |
| `both` | PostgreSQL y JSONL; tiene éxito si al menos uno escribe |

## Variables

| Variable | Default | Uso |
|---|---|---|
| `AUDITOR_TRACE_BACKEND` | `jsonl` | Backend(s) de traza |
| `AUDITOR_TRACE_PATH` | `data/audit_trace.jsonl` | Respaldo local |
| `AUDITOR_DATABASE_URL` | vacío | DSN de PostgreSQL |
| `AUDITOR_DB_STATEMENT_TIMEOUT_MS` | `2000` | Límite por escritura |
| `AUDITOR_ALLOW_EPHEMERAL_TRACE` | `false` | Permite producción sin PostgreSQL |

En producción `AUDITOR_DATABASE_URL` es obligatorio salvo que
`AUDITOR_ALLOW_EPHEMERAL_TRACE=true`.

## Esquema

La migración idempotente está en `migrations/001_audit_trace.sql` y crea la
tabla `audit_trace` con payloads `JSONB`, `started_at`, `finished_at`,
`latency_ms`, `warnings`, `error` y dos índices (`execution_id` y
`created_at DESC`).

```bash
AUDITOR_DATABASE_URL='postgresql://...' python3 scripts/init_db.py
```

El script puede ejecutarse varias veces sin error.

## Supabase y Neon

- **Supabase (recomendado 24/7):** usar el *Session Pooler* por el puerto
  `5432`, que soporta IPv4 desde Render, con `sslmode=require`.
- **Neon:** usar la cadena *pooled* y aceptar el consumo de horas de cómputo.
  Pausar el keep-alive cuando no se esté probando o dejar que el ping despierte
  Render sin consultar la base. No apuntar UptimeRobot a un `/health` que
  consulte la base.

## Registro

Cada invocación deja exactamente un registro con:

```json
{
  "execution_id": "EXE-0007",
  "iteration": 1,
  "step": 5,
  "agent_id": "AG-AUD",
  "contract_version": "1.0",
  "status": "completed",
  "input_payload": {},
  "output_payload": {},
  "data_sources": [],
  "warnings": [],
  "error": null,
  "started_at": "2026-12-06T21:00:00-04:00",
  "finished_at": "2026-12-06T21:00:01-04:00",
  "latency_ms": 42
}
```

Los cuerpos inválidos se guardan truncados como
`{"raw_body": "...", "parse_error": "invalid_json"}`. Nunca se registran
credenciales ni DSNs.
