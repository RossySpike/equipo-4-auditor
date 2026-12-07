# Ficha de registro — AG-AUD (Equipo 04)

| Campo | Valor |
|---|---|
| Agente | `AG-AUD` |
| Versión del contrato | `1.0` |
| Versión del servicio | `1.0.0` |
| Stack | FastAPI + Python 3.12 (desviación permitida de n8n) |
| Base pública | `https://ag-aud.onrender.com` |
| Health | `https://ag-aud.onrender.com/webhook/ag-aud/health` |
| Invoke | `https://ag-aud.onrender.com/webhook/ag-aud/invoke` |
| Mock | `https://ag-aud.onrender.com/webhook/ag-aud-mock/invoke` |
| Estado del despliegue | Pendiente de publicar en Render; rutas y contratos congelados |

## Latencia

Medición local con `scripts/benchmark_latency.py`, 30 peticiones por escenario,
modo determinista (`AUDITOR_AI_ENABLED=false`):

| Escenario | p50 | p95 | p99 |
|---|---:|---:|---:|
| `completed` | medir | medir | medir |
| `rejected` | medir | medir | medir |
| `needs_info` | medir | medir | medir |
| `failed` (JSON inválido) | medir | medir | medir |
| mock | medir | medir | medir |

Timeout recomendado para el orquestador: `max(p95 × 2, 5 s)`. El valor final se
actualiza con la URL pública antes de la defensa.

## Ejemplos de respuesta

- `examples/response_completed.json`
- `examples/response_rejected.json`
- `examples/response_failed.json`
- `examples/response_needs_info.json`
- Solicitud de ejemplo: `examples/payload.json`

## Contrato operativo

- Siempre HTTP 200 en las rutas de invoke; el resultado va en `status`.
- Estados: `completed`, `rejected`, `needs_info`, `failed`.
- `needs_info` incluye `output.missing_info`.
- `failed` incluye `error.code` (`INVALID_REQUEST`, `LLM_ERROR`,
  `INTERNAL_ERROR`) y `error.retryable`.
- Fechas ISO con offset `-04:00`.
- `content_hash` v1 documentado en `docs/contracts/content-hash-v1.md`.

## Pruebas del mock

```bash
curl -s -X POST 'https://ag-aud.onrender.com/webhook/ag-aud-mock/invoke?scenario=completed'
curl -s -X POST 'https://ag-aud.onrender.com/webhook/ag-aud-mock/invoke?scenario=rejected'
curl -s -X POST 'https://ag-aud.onrender.com/webhook/ag-aud-mock/invoke?scenario=failed'
curl -s -X POST 'https://ag-aud.onrender.com/webhook/ag-aud-mock/invoke?scenario=needs_info'
```
