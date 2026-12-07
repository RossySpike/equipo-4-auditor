# Despliegue en Render — AG-AUD

## Servicio

El repositorio incluye `Dockerfile` (Python 3.12, usuario no root, arranque con
`$PORT`) y `render.yaml` (servicio Docker free, health check canónico).

Blueprints:

```bash
# En Render: New + Blueprint -> seleccionar render.yaml
# O servicio manual:
#   Runtime: Docker
#   Health Check Path: /webhook/ag-aud/health
```

El contenedor escucha en el puerto que Render inyecta:

```bash
docker build -t ag-aud .
docker run --rm -p 8080:8080 -e PORT=8080 \
  -e AUDITOR_ENV=development -e AUDITOR_SIGNING_KEY=dev-only ag-aud
```

## Variables de producción

| Variable | Obligatoria | Nota |
|---|---|---|
| `AUDITOR_ENV=production` | sí | Activa las guardas de arranque |
| `AUDITOR_SIGNING_KEY` | sí | Secreto; sin ella el arranque falla |
| `AUDITOR_DATABASE_URL` | sí | Supabase Session Pooler o Neon |
| `AUDITOR_TRACE_BACKEND=both` | recomendado | PostgreSQL + respaldo JSONL |
| `AUDITOR_ALLOW_EPHEMERAL_TRACE=false` | recomendado | Evita producción sin traza durable |
| `AUDITOR_MOCK_ENABLED=true` | sí | Mock de integración en línea |
| `AUDITOR_AI_ENABLED` | opcional | `false` para modo determinista |
| `AUDITOR_AI_FAILURE_POLICY=fail` | recomendado | Errores de IA → `failed/LLM_ERROR` |
| `AI_KEY` | si IA activa | Secreto del proveedor |

En Render las variables secretas se marcan `sync: false` y se cargan en el
panel; nunca se versionan.

## Migración

```bash
AUDITOR_DATABASE_URL="$AUDITOR_DATABASE_URL" python3 scripts/init_db.py
```

Ejecutar antes de la primera invocación real. El script es idempotente.

## Keep-alive

UptimeRobot puede llamar `GET /webhook/ag-aud/health` cada 5 minutos. Ese
endpoint es estático y **no consulta la base**, por lo que no consume horas de
Neon. Si se usa Neon, pausar el monitor cuando no se esté probando.

## Verificación

```bash
curl -s https://<servicio>.onrender.com/webhook/ag-aud/health
curl -s -X POST https://<servicio>.onrender.com/webhook/ag-aud/invoke \
  -H 'Content-Type: application/json' --data @examples/payload.json
curl -s -X POST 'https://<servicio>.onrender.com/webhook/ag-aud-mock/invoke?scenario=failed'
python3 scripts/benchmark_latency.py --url https://<servicio>.onrender.com \
  --scenario completed --requests 30
```
