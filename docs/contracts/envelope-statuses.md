# Matriz de estados del sobre AG-AUD v1.0

El sobre siempre responde **HTTP 200**; el resultado se expresa en `status`.
Esta matriz es la fuente de verdad para el orquestador y para AG-AUD.

| `status` | `output.veredicto` | `output.score` | `output.missing_info` | `error` |
|---|---|---|---|---|
| `completed` | `APROBADO` | entero 0–100 | `[]` | `null` |
| `rejected` | `RECHAZADO` | entero 0–100 | `[]` | `null` |
| `needs_info` | `null` | `null` | no vacío | `null` |
| `failed` | `null` | `null` | `[]` | no nulo |

## Códigos de error

| Código | `retryable` | Disparador |
|---|---|---|
| `INVALID_REQUEST` | `false` | JSON malformado, cuerpo no-objeto, versión/agente incorrectos, tipo inválido, campo del sobre ausente |
| `LLM_ERROR` | `true` | Timeout, 429, cuota, 5xx, bloqueo o respuesta inutilizable del proveedor |
| `LLM_ERROR` | `false` | IA habilitada sin `AI_KEY` o con credencial en blanco |
| `INTERNAL_ERROR` | `true` | Excepción no controlada después de aceptar la invocación |

## `missing_info`

`output.missing_info` es una lista de rutas JSON en orden canónico:

```text
input.brief
input.brief.objetivo
input.brief.audiencia
input.borrador
input.borrador.asset_url
input.copy
input.copy.caption
input.context_pack
```

Si falta `input` se reportan las cuatro secciones. Un `context_pack` vacío es
auditable y no se reporta como faltante.

## Ejemplo `completed`

```json
{
  "contract_version": "1.0",
  "execution_id": "EXE-0007",
  "agent_id": "AG-AUD",
  "status": "completed",
  "output": {
    "veredicto": "APROBADO",
    "score": 100,
    "checks": [],
    "hallazgos": [],
    "return_to": null,
    "approval_id": "APP-20261206-a1b2c3d4",
    "content_hash": "59926a1669265fc7e93841c07c9b1d03dabf0c7675636effd4fe64450b1f85c3",
    "content_signature": "7062e4330286192a1aea8ba031389777b896401855e78df6cc2d33a4fa4ef90f",
    "missing_info": []
  },
  "data_sources": [],
  "warnings": [],
  "error": null,
  "started_at": "2026-12-06T21:00:00-04:00",
  "finished_at": "2026-12-06T21:00:01-04:00"
}
```

## Ejemplo `rejected`

```json
{
  "contract_version": "1.0",
  "execution_id": "EXE-0008",
  "agent_id": "AG-AUD",
  "status": "rejected",
  "output": {
    "veredicto": "RECHAZADO",
    "score": 68,
    "checks": [],
    "hallazgos": [
      {"criterio": "Alineación Estratégica y Audiencia", "detalle": "Falta CTA.", "severidad": "media"}
    ],
    "return_to": "AG-EST",
    "approval_id": null,
    "content_hash": null,
    "content_signature": null,
    "missing_info": []
  },
  "data_sources": [],
  "warnings": [],
  "error": null,
  "started_at": "2026-12-06T21:05:00-04:00",
  "finished_at": "2026-12-06T21:05:01-04:00"
}
```

## Ejemplo `needs_info`

```json
{
  "contract_version": "1.0",
  "execution_id": "EXE-0010",
  "agent_id": "AG-AUD",
  "status": "needs_info",
  "output": {
    "veredicto": null,
    "score": null,
    "checks": [],
    "hallazgos": [],
    "return_to": null,
    "approval_id": null,
    "content_hash": null,
    "content_signature": null,
    "missing_info": ["input.brief.objetivo", "input.copy.caption"]
  },
  "data_sources": [],
  "warnings": [],
  "error": null,
  "started_at": "2026-12-06T21:15:00-04:00",
  "finished_at": "2026-12-06T21:15:01-04:00"
}
```

## Ejemplo `failed`

```json
{
  "contract_version": "1.0",
  "execution_id": "EXE-0009",
  "agent_id": "AG-AUD",
  "status": "failed",
  "output": {
    "veredicto": null,
    "score": null,
    "checks": [],
    "hallazgos": [],
    "return_to": null,
    "approval_id": null,
    "content_hash": null,
    "content_signature": null,
    "missing_info": []
  },
  "data_sources": [],
  "warnings": [],
  "error": {
    "code": "LLM_ERROR",
    "message": "La revisión con IA no está disponible.",
    "retryable": true
  },
  "started_at": "2026-12-06T21:10:00-04:00",
  "finished_at": "2026-12-06T21:10:01-04:00"
}
```
