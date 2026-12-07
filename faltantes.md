# Faltantes de cumplimiento — AG-AUD vs. `prompt.md`

**Fecha de revisión:** 2026-12-06  
**Repositorio:** `equipo-4-auditor`  
**Referencia:** `prompt.md` (acuerdos de integración del equipo orquestador)  
**Alcance:** revisión de código, contrato, rutas, pruebas y artefactos de entrega. No se modificó el código.

---

## Veredicto breve

El **núcleo funcional del AG-AUD sí está implementado**: contrato JSON interno, siete controles, score/veredicto, `return_to`, `hallazgos`, `content_hash`, firma HMAC, `data_sources` y traza local. La suite actual pasa (**486 pruebas**).

Sin embargo, **no cumple los acuerdos de integración del prompt**: las rutas no son las pactadas, no hay mock, no siempre responde HTTP 200, no soporta `needs_info`/`missing_info`, no emite `failed`/`LLM_ERROR`/`retryable`, las fechas no están en `-04:00`, no hay evidencia de despliegue en Render ni de latencia/registro. Por tanto, **no está listo para integrarse tal como está**.

---

## Matriz de cumplimiento

| # | Requisito del prompt | Estado | Evidencia / observación |
|---:|---|---|---|
| 1 | Contrato JSON v1.0, campos en `snake_case`, sin renombrar campos | ✅ Cumple | Los campos externos son `snake_case`. El alias interno `copy_payload` se serializa como `copy` (`app/models.py:60-68`). |
| 2 | `status` con `completed`, `needs_info`, `rejected` o `failed` | ❌ No cumple | Solo acepta `completed`, `rejected`, `failed`; `needs_info` está excluido (`app/models.py:131`). Además `failed` no se produce nunca. |
| 3 | Responder **siempre HTTP 200** con el sobre del contrato | ❌ No cumple | Validación inválida → **422**; fallo al escribir la traza → **500**. No hay manejadores globales (`app/main.py`). |
| 4 | `POST .../webhook/ag-xxx/invoke` | ❌ No cumple | Solo existe `POST /invoke` (`app/main.py:27`; OpenAPI solo publica `/health` y `/invoke`). |
| 5 | `GET .../webhook/ag-xxx/health` | ❌ No cumple | Solo existe `GET /health` (`app/main.py:22`). |
| 6 | Mock `.../webhook/ag-xxx-mock/invoke` | ❌ No cumple | No existe ruta mock ni mock en línea. |
| 7 | Fechas ISO con zona `-04:00` | ❌ No cumple | `started_at`/`finished_at` se generan en UTC (`app/service.py:57,147`) y salen como `Z` o `+00:00`. |
| 8 | Informar cuánto tarda el agente en responder | ❌ No cumple | No hay latencia declarada, SLA ni medición publicada en README/registro. |
| 9 | Nada de claves en el código; todo en variables de entorno | ⚠️ Parcial | `AI_KEY` y `AUDITOR_SIGNING_KEY` se leen del entorno, pero existe una clave de firma de desarrollo hardcodeada como fallback (`app/config.py:11`). |
| 10 | Enviar JSON de ejemplo de lo que recibe **y devuelve**, o mock en línea | ⚠️ Parcial | Hay `examples/payload.json` de entrada; la respuesta solo aparece inline en README/docs. No hay archivo de respuesta ni mock. |
| 11 | Incluir versión (`1.0`) para el Acta y Registro | ⚠️ Parcial | `contract_version: "1.0"` y `app.__version__ = "1.0.0"` existen, pero no hay ficha de registro con versión + URL + latencia. |
| 12 | Errores de IA → `failed`, `code: "LLM_ERROR"`, `retryable: true` | ❌ No cumple | Gemini se captura y se degrada a auditoría determinista con `warnings`; nunca se emite `failed`. `AuditError` solo tiene `code` y `message`, sin `retryable` (`app/models.py:122-124`; `app/service.py:74-81`). |
| 13 | `needs_info` con `output.missing_info` | ❌ No cumple | No existe `output.missing_info` (`app/models.py:111-119`); si faltan secciones del `input`, responde 422. Los tests incluso rechazan `needs_info` (`tests/test_models.py:334-351`). |
| 14 | Acordar con AG-PUB la fórmula exacta de `content_hash` | ⚠️ Parcial | La fórmula está implementada y documentada: `SHA-256(asset_url + "\n" + caption + "\n" + ",".join(hashtags))` (`app/signing.py:11-19`; `README.md:116`). No hay evidencia de acuerdo con AG-PUB ni de que la fórmula quedara en acta. |
| 15 | AG-AUD debe devolver `hallazgos[]` al rechazar (`return_to`) | ✅ Cumple | `output.hallazgos[]` incluye `criterio`, `detalle` y `severidad`; `return_to` se calcula por prioridad (`app/service.py:27-35,96-104`). |
| 16 | Servicio en línea 24/7 en Render, URL `*.onrender.com` | ❌ No evidenciado | No hay URL pública, `Dockerfile`, `render.yaml` ni configuración de despliegue en el repo. |
| 17 | Neon/PostgreSQL para datos y traza del agente (stack recomendado) | ⚠️ Parcial | La traza se escribe en un JSONL local (`app/trace.py:13-24`; `app/config.py:37`), en `data/` (ignorado por git). No hay conexión a Neon ni a Supabase. No bloquea el contrato JSON, pero la traza no sobrevive a un redeploy de Render. |
| 18 | UptimeRobot con ping cada 5 min | ❔ No verificable | No hay configuración ni documentación de keep-alive en el repo. Es una tarea externa que no se puede confirmar. |
| 19 | Stack n8n + OpenRouter (recomendado) | ⚠️ Desviación permitida | Usa FastAPI + Gemini. La línea 21 del prompt permite otro stack si se respeta contrato y rutas; no es bloqueante por sí mismo, pero debe informarse al orquestador. |
| 20 | Render con plan gratis y Docker | ❌ No evidenciado | No hay `Dockerfile`; el README levanta `uvicorn` en el puerto 8000 y no se observa lectura de `$PORT`, que Render inyecta. |

---

## Faltantes bloqueantes para la integración

### 1. Rutas de integración y mock

**Actual**

- `GET /health`
- `POST /invoke`

**Pedido**

- `GET https://<servicio>.onrender.com/webhook/ag-aud/health`
- `POST https://<servicio>.onrender.com/webhook/ag-aud/invoke`
- `POST https://<servicio>.onrender.com/webhook/ag-aud-mock/invoke`

**Impacto:** el orquestador recibirá **404** si llama las rutas pactadas. No hay endpoint mock para pruebas.

**Acción:** agregar las rutas (o un prefijo/alias), implementar el mock y documentar la URL pública.

---

### 2. “Siempre HTTP 200” no se cumple

Se comprobó que:

- Un cuerpo inválido devuelve **422**:
  ```json
  {"detail":[{"type":"missing","loc":["body","contract_version"], ...}]}
  ```
- Un fallo al escribir la traza devuelve **500 Internal Server Error**.

Además, los tests actuales fijan el 422 como comportamiento esperado (`tests/test_api.py:23-26,68-123`; `openspec/specs/auditor-api/spec.md:21,26`).

**Acción:** agregar manejadores para `RequestValidationError` y excepciones no controladas que devuelvan HTTP 200 con el sobre del contrato y `status: "failed"` o `"needs_info"`.

---

### 3. Falta `needs_info` + `output.missing_info`

El prompt pide que, si el agente no puede continuar por datos faltantes, responda `status: "needs_info"` e indique lo que falta en `output.missing_info`.

Hoy:

- `needs_info` no está permitido en el `Literal` de `status`.
- `missing_info` no existe en `AuditOutput`.
- Si faltan `brief`, `borrador`, `copy` o `context_pack`, el servicio responde 422 en vez de un sobre `needs_info`.

**Acción:** ampliar el contrato de respuesta, agregar `missing_info` y actualizar tests/specs.

---

### 4. Falta el camino `failed` con `LLM_ERROR` y `retryable`

El prompt pide que los errores de IA (por ejemplo, 429 del proveedor) devuelvan el sobre con:

```json
{
  "status": "failed",
  "error": {
    "code": "LLM_ERROR",
    "retryable": true
  }
}
```

Hoy:

- `AuditError` solo tiene `code` y `message`; no tiene `retryable`.
- Ante error/timeout de Gemini se usa la auditoría determinista y se agrega un `warning`; el `status` sigue siendo `completed` o `rejected`.
- No existe ningún código `LLM_ERROR`.

**Nota:** el fallback determinista es una buena práctica de resiliencia, pero **no es el formato de error acordado**. Hay que decidir con el orquestador si se mantiene el fallback o se devuelve `failed`; si se mantiene, debe documentarse como excepción al contrato.

---

### 5. Fechas en `-04:00`

Las respuestas usan UTC:

```text
started_at:  2026-12-07T00:57:00.048993Z
finished_at: 2026-12-07T00:57:00.049282Z
```

La traza usa `+00:00` (`app/main.py:43-44` con `response.started_at.isoformat()`).

**Acción:** generar `started_at`/`finished_at` con zona `America/Caracas` o `timezone(timedelta(hours=-4))`, y actualizar tests. Considerar también la fecha de `approval_id`, que hoy usa UTC.

---

### 6. No hay evidencia de despliegue en Render

No se encontró:

- `Dockerfile`
- `render.yaml` / blueprint
- URL pública `*.onrender.com`
- comando de arranque que use `$PORT`
- variables de entorno configuradas para Render

El README solo muestra ejecución local:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

**Acción:** agregar Dockerfile/blueprint, usar `$PORT`, definir `AI_KEY`, `AUDITOR_SIGNING_KEY` y `AUDITOR_TRACE_PATH` en Render, desplegar y publicar la URL.

---

### 7. La traza no es persistente ni compartida (brecha para 24/7 y Acta)

La traza se guarda en `data/audit_trace.jsonl` (`app/trace.py:13-24`). En Render el disco es efímero: la traza se pierde en cada redeploy/restart y no queda disponible para el Acta ni para el orquestador. Esto **no impide el contrato JSON**, pero sí incumple la expectativa de trazabilidad central 24/7.

**Acción:** persistir en Neon/PostgreSQL (o Supabase con Session Pooler, puerto 5432). Mantener el JSONL solo como respaldo local. Si se usa Neon, evitar que el `/health` consulte la BD para no consumir horas de cómputo.

---

### 8. Falta la ficha de registro: latencia + versión + URL del mock

El prompt pide que cada equipo informe:

- JSON de ejemplo de entrada y salida (o mock en línea).
- Tiempo estimado de respuesta.
- Versión (`1.0`).
- URL del mock.

Hoy existen `contract_version: "1.0"` y `app.__version__: "1.0.0"`, pero **no hay un documento/registro** que consolide versión, URL, latencia y ejemplos de respuesta. La latencia real tampoco está medida ni publicada.

**Acción:** crear una ficha de entrega (por ejemplo `docs/entrega/registro-ag-aud.md`) con URL, versión, latencia p50/p95 con y sin IA, y enlaces a los JSON de ejemplo.

---

### 9. Falta el JSON de respuesta de ejemplo

`examples/payload.json` solo contiene la solicitud. No hay archivos de respuesta para los casos:

- `completed` / `APROBADO`
- `rejected` / `RECHAZADO`
- `failed` / `LLM_ERROR`
- `needs_info` / `missing_info`

**Acción:** agregar `examples/response_completed.json`, `response_rejected.json`, `response_failed.json` y `response_needs_info.json` (o un mock que los exponga).

---

## Faltantes de contrato y entrega (no bloqueantes, pero necesarios para el Acta)

### 10. Acuerdo formal del `content_hash` con AG-PUB

La fórmula implementada es:

```text
SHA-256(asset_url + "\n" + caption + "\n" + ",".join(hashtags))
```

El prompt propone como ejemplo `SHA-256(asset_url + caption)`. La diferencia es relevante: separadores, inclusión de hashtags y orden de hashtags. No hay evidencia de que AG-PUB (Eq. 07) haya confirmado esta fórmula ni de que esté en el acta.

**Acción:** acordar con AG-PUB la cadena exacta, el encoding, el orden de hashtags y el separador; documentarlo y alinear ambos agentes.

### 11. Clave de firma hardcodeada

`app/config.py:11` define:

```python
DEVELOPMENT_SIGNING_KEY = "dev-insecure-auditor-signing-key"
```

Si en producción no se configura `AUDITOR_SIGNING_KEY`, el servicio firma con una clave conocida y pública. Aunque emite un warning, contradice el espíritu de “nada de claves en el código”.

**Acción:** exigir `AUDITOR_SIGNING_KEY` en producción (fail-fast o `failed` controlado) y dejar el fallback solo para tests.

### 12. Dependencia de Gemini, no de OpenRouter

`requirements.txt` incluye `google-generativeai` y el servicio usa `AI_KEY` de Gemini. La línea 21 del prompt permite otro stack, así que **no es un incumplimiento obligatorio**, pero sí una desviación del stack recomendado que debe comunicarse al orquestador.

### 13. No hay flujo n8n exportable

No existe un `.json` de workflow n8n. Si el equipo mantiene FastAPI, no es bloqueante, pero debe quedar claro en la entrega que no habrá workflow n8n.

---

## Lo que sí cumple (para no perderlo al corregir)

- ✅ Contrato de solicitud v1.0 con `contract_version`, `execution_id`, `step`, `iteration`, `agent_id`, `business_profile_id`, `user_request`, `input` y `sent_at`.
- ✅ Campos externos en `snake_case`.
- ✅ Los siete controles documentados, en orden (`app/checks.py:488-499`).
- ✅ Score 0-100, umbral configurable y veredicto `APROBADO`/`RECHAZADO`.
- ✅ `return_to` con prioridad `AG-EST` → `AG-BOR` → `AG-COP`.
- ✅ `hallazgos[]` en rechazos, con severidad.
- ✅ `approval_id`, `content_hash` y `content_signature` en aprobaciones; `null` en rechazos.
- ✅ `data_sources[]` con `source`/`ref`.
- ✅ `warnings[]` y `error` en el sobre.
- ✅ Traza append-only local (aunque no persistente en la nube).
- ✅ Variables de entorno para IA y firma; `.env` ignorado por git.
- ✅ Revisión semántica opcional con Gemini y reconciliación fail-closed.
- ✅ Suite de 486 pruebas pasando.

---

## Checklist mínimo para cerrar la integración

- [ ] Agregar `POST /webhook/ag-aud/invoke`.
- [ ] Agregar `GET /webhook/ag-aud/health`.
- [ ] Agregar `POST /webhook/ag-aud-mock/invoke`.
- [ ] Devolver HTTP 200 con sobre en validaciones inválidas y errores internos.
- [ ] Soportar `status: "needs_info"` y `output.missing_info`.
- [ ] Soportar `status: "failed"` con `error.code: "LLM_ERROR"` y `error.retryable: true`.
- [ ] Generar `started_at`/`finished_at` con offset `-04:00`.
- [ ] Publicar URL de Render y dejar el servicio despierto 24/7.
- [ ] Persistir la traza en Neon/PostgreSQL (o Supabase).
- [ ] Publicar latencia estimada y ficha de registro con versión `1.0`.
- [ ] Publicar JSON de respuesta de ejemplo para `completed`, `rejected`, `failed` y `needs_info`.
- [ ] Confirmar con AG-PUB la fórmula exacta de `content_hash`.
- [ ] Eliminar o aislar la clave de firma hardcodeada.

---

## Evidencia de verificación

```bash
# La suite actual pasa
python3 -m pytest -q
# 486 tests collected / passed

# OpenAPI solo expone /health y /invoke
python3 - <<'PY'
from fastapi.testclient import TestClient
from app.main import app
print(list(TestClient(app).get("/openapi.json").json()["paths"]))
PY
# ['/health', '/invoke']

# Una solicitud inválida devuelve 422, no un sobre con status failed
# Un fallo de escritura de traza devuelve 500
```

**Conclusión:** el agente está bien construido en su lógica interna, pero **todavía no cumple el contrato operativo de integración** que pide `prompt.md`. Los faltantes de las secciones 1 a 9 son los que impiden conectarlo con el orquestador sin retrabajo.
