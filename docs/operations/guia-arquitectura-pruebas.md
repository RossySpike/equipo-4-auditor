# Guía de arquitectura y verificación continua — AG-AUD

**Propósito:** servir de protocolo de trabajo para implementar el cambio
`align-integration-contract` sin romper el núcleo determinista del auditor y
demostrar, **bloque por bloque**, que cada cosa quedó bien.

**Referencias obligatorias:**

- `prompt.md` — acuerdo operativo del equipo orquestador.
- `faltantes.md` — diagnóstico de brechas frente a ese acuerdo.
- `openspec/changes/align-integration-contract/` — propuesta, diseño, tareas y
  delta de especificación.
- `tests/test_integration_contract.py`, `tests/test_integration_security.py` y
  `tests/test_integration_artifacts.py` — criterios de aceptación ya escritos.

> **Regla de oro:** las pruebas de integración describen el contrato acordado.
> No se debilitan, borran ni "ajustan" para que pasen. Si una prueba contradice
> el acuerdo, primero se corrige la especificación (`openspec/`) y después la
> prueba. El código se adapta al contrato, no al revés.

---

## 0. Estado de partida (2026-12-06)

La suite ya contiene las pruebas del contrato objetivo y por eso está en rojo
de forma intencional:

| Métrica | Valor |
|---|---|
| Pruebas recolectadas | **621** |
| Pasan | **446** |
| Fallan | **175** |

Distribución de fallos actuales:

| Archivo | Fallos | Qué representa |
|---|---:|---|
| `tests/test_integration_contract.py` | 74 | Rutas canónicas, HTTP 200, `needs_info`, `failed/LLM_ERROR`, `-04:00`, mock, latencia y traza |
| `tests/test_integration_security.py` | 36 | Configuración segura, clave efímera, guardas de producción y documentación de variables |
| `tests/test_api.py` | 28 | Superficie HTTP y validación del sobre |
| `tests/test_integration_artifacts.py` | 21 | Ejemplos, documentos, Docker, Render, migración y benchmark |
| `tests/test_config.py` | 4 | Nuevas variables de configuración |
| `tests/test_contract.py` | 4 | Clasificador y sobres de error |
| `tests/test_gemini.py` | 3 | Política estricta de fallo de IA |
| `tests/test_models.py` | 2 | Estados y `error.retryable` |
| `tests/test_service.py`, `test_signing.py`, `test_signing_trace.py` | 3 | Reloj `-04:00` y forma de la traza |

**Cómo interpretarlo:** estos fallos son la lista de trabajo, no regresiones.
Antes de tocar código hay que ejecutar la suite y guardar la línea base. Al
terminar cada bloque debe bajar el número de fallos del bloque, sin aumentar
los de otros bloques.

---

## 1. Arquitectura objetivo

### 1.1 Principios que no se negocian

1. **Una sola aplicación FastAPI.** No se migra a n8n ni se parte en dos
   servicios. La línea 21 de `prompt.md` permite otro stack si se respetan
   contrato y rutas.
2. **El motor determinista se conserva.** Los siete controles, sus pesos, el
   cálculo `score = 100 - Σ pesos`, la regla de fallo severo, la prioridad
   `AG-EST → AG-BOR → AG-COP`, `hallazgos`, `data_sources`, `approval_id`,
   `content_hash` y la firma HMAC no cambian.
3. **El contrato vive en el borde.** Toda invocación que llegue a una ruta de
   invoke responde **HTTP 200** con el sobre, y el resultado se expresa en
   `status`. Las excepciones de infraestructura previas al proceso son la única
   excepción razonable.
4. **La traza no decide la respuesta.** Si falla PostgreSQL o el JSONL, la
   auditoría se devuelve igual; el fallo se registra y, si aplica, se intenta el
   respaldo local.
5. **Configuración solo por entorno.** Ninguna clave, DSN ni secreto en el
   código. En producción, la ausencia de `AUDITOR_SIGNING_KEY` debe fallar al
   arrancar, no firmar con una clave conocida.
6. **Compatibilidad hacia atrás.** `/health` y `/invoke` siguen funcionando
   como alias; los campos existentes se mantienen y `missing_info` es aditivo.

### 1.2 Capas y responsabilidades

| Módulo | Responsabilidad | No debe hacer |
|---|---|---|
| `app/main.py` | Ensamblar la app: routers, middleware, handlers, `lifespan` y versión | Lógica de auditoría ni clasificación |
| `app/routes.py` | Leer cuerpo crudo, invocar al clasificador, llamar al servicio, escribir traza, responder | Reglas de negocio ni cálculo de score |
| `app/contract.py` | Clasificar la solicitud y construir sobres `failed`/`needs_info`; orden canónico de `missing_info` | Ejecutar controles ni llamar a la IA |
| `app/clock.py` | `APP_TZ = timezone(timedelta(hours=-4))` y `now_app()` | Leer entorno |
| `app/models.py` | Contrato Pydantic, estados y validación de combinaciones | Lógica de auditoría o I/O |
| `app/service.py` | Orquestar controles, IA opcional, score, veredicto, ruteo y firma | Conocer HTTP, request/response ni rutas |
| `app/checks.py` | Siete controles deterministas y puros | Red, reloj, base de datos o mutar la solicitud |
| `app/gemini.py` | Adaptador de IA, prompt, parseo y reconciliación *fail-closed* | Decidir el `status` HTTP |
| `app/signing.py` | Hash SHA-256 y HMAC, `approval_id` | Leer secretos globales |
| `app/trace.py` | Almacenes `jsonl`/`postgres`/`both` y resultado *best-effort* | Cambiar la respuesta o consultarse desde `/health` |
| `app/config.py` | `Settings`, defaults, validación y guardas de entorno | Contener claves literales |

Dirección de dependencias recomendada:

```text
main ──► routes ──► contract
              └──► service ──► checks
                          ├──► gemini
                          ├──► signing
                          ├──► clock
                          └──► models
main ──► trace ──► config
routes ──► config
```

`checks`, `signing` y `clock` deben poder probarse sin FastAPI, sin red y sin
variables de entorno.

### 1.3 Flujo de una invocación

```text
Cuerpo HTTP
  │
  ├─ no es JSON / no es objeto ............... failed  INVALID_REQUEST (retryable=false)
  ├─ sobre inválido (versión, agente, tipos) . failed  INVALID_REQUEST (retryable=false)
  ├─ faltan datos de negocio ................. needs_info + output.missing_info
  ├─ validación estricta restante ............ failed  INVALID_REQUEST (retryable=false)
  └─ solicitud válida
        ├─ IA deshabilitada .................. auditoría determinista
        ├─ IA habilitada y proveedor falla ... failed  LLM_ERROR (retryable=true)
        ├─ IA habilitada sin credencial ...... failed  LLM_ERROR (retryable=false)
        └─ IA habilitada y responde .......... auditoría reconciliada
  │
  ├─ respuesta 200 con sobre
  └─ traza best-effort (una fila por invocación; ninguna en /health)
```

Orden de clasificación: **sintaxis → sobre → completitud de negocio →
validación estricta**. No se puede invertir: si se valida con Pydantic primero,
lo que falta se convierte en `422` y se pierde la distinción entre
`needs_info` e `INVALID_REQUEST`.

Rutas de `missing_info` en orden canónico:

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

Si falta `input`, se reportan las cuatro secciones. Un `context_pack` vacío es
auditable y **no** es información faltante.

### 1.4 Matriz de estados

| `status` | `output.veredicto` | `output.score` | `output.missing_info` | `error` |
|---|---|---|---|---|
| `completed` | `APROBADO` | entero 0–100 | `[]` | `null` |
| `rejected` | `RECHAZADO` | entero 0–100 | `[]` | `null` |
| `needs_info` | `null` | `null` | no vacío | `null` |
| `failed` | `null` | `null` | `[]` | no nulo |

Códigos de error:

| Código | `retryable` | Disparador |
|---|---|---|
| `INVALID_REQUEST` | `false` | JSON malformado, cuerpo no-objeto, versión/agente incorrectos, tipo inválido, campo del sobre ausente |
| `LLM_ERROR` | `true` | Timeout, 429, cuota, 5xx, bloqueo o respuesta inutilizable del proveedor |
| `LLM_ERROR` | `false` | IA habilitada sin `AI_KEY` o con credencial en blanco |
| `INTERNAL_ERROR` | `true` | Excepción no controlada **después** de aceptar la invocación |

Los mensajes deben estar sanitizados: sin claves, prompts, payload del
proveedor, trazas de pila ni rutas internas.

### 1.5 Rutas

| Método | Ruta | Visible en OpenAPI | Notas |
|---|---|---|---|
| `GET` | `/webhook/ag-aud/health` | Sí | Estático; no consulta base de datos ni escribe traza |
| `POST` | `/webhook/ag-aud/invoke` | Sí | Ruta canónica de auditoría |
| `POST` | `/webhook/ag-aud-mock/invoke` | Sí | Mock determinista, sin checks, IA, firma ni traza |
| `GET` | `/health` | No | Alias retrocompatible del health canónico |
| `POST` | `/invoke` | No | Alias retrocompatible del invoke canónico |

El mock resuelve el escenario en este orden: query `scenario`, cuerpo
`scenario`, cuerpo `mock_scenario`, y por defecto `completed`. Debe aceptar
`completed`, `rejected`, `failed` y `needs_info`, reutilizar `execution_id` si
viene y responder `Cache-Control: no-store`.

### 1.6 Invariantes que cualquier cambio debe respetar

- Siete controles, en el mismo orden y con los mismos pesos; nombres de
  criterio estables.
- `APROBADO` exige `score >= umbral` y ausencia de fallo severo.
- Rechazo siempre con `return_to` no nulo y al menos un `hallazgo`.
- Aprobación con `approval_id`, `content_hash` y `content_signature`; rechazo
  con esos tres campos en `null`.
- `content_hash` v1: `SHA-256( asset_url + "\n" + caption + "\n" + ",".join(hashtags) )`
  en UTF-8, sin normalización ni reordenamiento.
- Firma: `HMAC-SHA256(signing_key, content_hash)`.
- `data_sources` deduplicadas y con `source`/`ref`.
- Fechas ISO con offset `-04:00`, incluida la fecha de `approval_id` y la traza.
- `warnings` sanitizados; nunca claves ni contenido sensible.

---

## 2. Estrategia de pruebas

### 2.1 Qué demuestra cada nivel

| Nivel | Archivos | Demuestra |
|---|---|---|
| Unitario puro | `test_checks*.py`, `test_models.py`, `test_signing*.py`, `test_verdict.py`, `test_trace.py`, `test_config.py` | Reglas, cálculo, criptografía, contrato Pydantic, persistencia JSONL y defaults |
| Unitario de orquestación | `test_service.py`, `test_contract.py`, `test_gemini.py` | Score, ruteo, política de IA, clasificación y sobres |
| Integración HTTP | `test_api.py`, `test_integration_contract.py` | Rutas, alias, HTTP 200, estados, `missing_info`, latencia, mock y traza |
| Seguridad/configuración | `test_integration_security.py` | Ausencia de secretos, clave efímera, guardas de producción y variables documentadas |
| Artefactos | `test_integration_artifacts.py` | Ejemplos válidos, documentos, Docker, Render, migración y benchmark |
| E2E manual | `curl` + script del README | Comportamiento real del proceso, tiempos y persistencia |

### 2.2 Mapa de pruebas por bloque

| Bloque | Pruebas que lo verifican |
|---|---|
| Contrato, estados y clasificación | `test_models.py`, `test_contract.py`, secciones de `test_integration_contract.py` para `failed`/`needs_info`, `test_api.py` |
| Rutas, mock y HTTP 200 | `test_api.py`, secciones de rutas/mock/latencia de `test_integration_contract.py` |
| IA estricta | `test_gemini.py`, `test_service.py`, sección de IA de `test_integration_contract.py` |
| Traza persistente | `test_trace.py`, `test_signing_trace.py`, sección de traza de `test_integration_contract.py` |
| Configuración segura | `test_config.py`, `test_integration_security.py` |
| `content_hash` v1 | `test_signing.py`, `test_integration_artifacts.py` |
| Despliegue y entrega | `test_integration_artifacts.py`, `test_integration_security.py` (README y `.env.example`) |
| No regresión | Suite completa (`621`) |

### 2.3 Reglas de aislamiento (suite hermética)

La suite **no puede** depender de red, credenciales reales ni base de datos:

- El fixture autouse `_disable_external_ai` mantiene `AUDITOR_AI_ENABLED=false`
  y borra `AI_KEY` / `AUDITOR_AI_KEY`.
- El fixture `client` usa `tmp_path` para `AUDITOR_TRACE_PATH` y una clave de
  prueba; no escribe en `data/`.
- Los unitarios de IA usan dobles (`FakeAuditor`, `_RaisingAuditor`), nunca el
  SDK real.
- PostgreSQL se prueba con un doble o, si se hace integración real, con un
  contenedor explícito; nunca contra la base de producción.
- Las pruebas de configuración usan `Settings(_env_file=None, ...)` para no
  depender del `.env` local.
- No se afirman instantes exactos: se comprueba el offset, el orden
  `started_at <= finished_at` y patrones.
- Toda aserción de seguridad busca que la clave, el prompt y la ruta interna
  **no** aparezcan en respuesta ni en logs.

### 2.4 Comandos de trabajo

```bash
# Suite completa (obligatorio antes de cerrar cualquier bloque)
python3 -m pytest -q

# Un archivo o un bloque
python3 -m pytest tests/test_integration_contract.py -q
python3 -m pytest tests/test_api.py tests/test_models.py tests/test_contract.py -q

# Por nombre de caso
python3 -m pytest -q -k "needs_info or llm_error or minus_four"

# Solo lo último que falló
python3 -m pytest -q --lf

# Primer fallo con contexto, para depurar
python3 -m pytest tests/test_integration_contract.py -q -x --tb=short
```

Cuando se quiera medir el avance:

```bash
python3 -m pytest --collect-only 2>/dev/null | tail -1   # total recolectado
python3 -m pytest -q 2>&1 | grep -c '^FAILED'            # fallos actuales
```

### 2.5 Cómo triar un fallo

1. **¿Es del bloque que estoy tocando?** Implementar, no tocar la prueba.
2. **¿Es un fallo de otro bloque?** Anotarlo; no mezclar cambios.
3. **¿La prueba contradice el diseño?** Detenerse, corregir
   `openspec/changes/align-integration-contract/` (spec/design) y recién
   entonces la prueba. Dejar constancia en el commit.
4. **¿Es un fallo intermitente?** Revisar estado global, orden de tests,
   archivos temporales o reloj. La suite debe ser determinista.

### 2.6 Reglas para modificar pruebas existentes

Los tests legados que fijaban `422` debían actualizarse porque el contrato
cambió a propósito. Eso ya está reflejado en los archivos modificados. A partir
de ahora:

- Cambiar una prueba solo si cambia el contrato y el delta de spec lo respalda.
- Mantener los casos de regresión del núcleo determinista.
- Agregar una prueba nueva por cada comportamiento nuevo, no solo por cada bug.
- Nunca usar `pytest.skip`, `xfail` o borrar asserts para alcanzar el verde.

---

## 3. Protocolo por cada cosa que se haga

Este es el ciclo obligatorio para cada tarea de
`openspec/changes/align-integration-contract/tasks.md`:

1. **Elegir una tarea pequeña** (por ejemplo `1.2`, no todo el bloque 1).
2. **Leer su criterio de verificación** en `tasks.md` y en la spec delta.
3. **Ejecutar primero las pruebas objetivo** y confirmar el rojo esperado.
4. **Implementar en la capa correcta**, según la tabla 1.2. No meter lógica de
   contrato en `main.py` ni lógica HTTP en `service.py`.
5. **Verde objetivo:** correr solo las pruebas del bloque.
6. **Verde de regresión:** correr la suite completa y comparar contra la línea
   base; no debe subir el número de fallos ajenos.
7. **Verificación manual** del bloque (curl, OpenAPI, arranque, Docker, etc.).
8. **Actualizar documentación y artefactos** que la tarea exija.
9. **Marcar la tarea** en `tasks.md` y registrar la evidencia.

### 3.1 Plantilla de evidencia

Agregar una fila por tarea cerrada, en el registro de trabajo del equipo o en
el cuerpo del PR:

| Fecha | Tarea | Cambios | Pruebas ejecutadas | Resultado | Verificación manual | Docs |
|---|---|---|---|---|---|---|
| 2026-12-06 | 1.1 | `app/clock.py`, `service.py` | `pytest tests/test_service.py tests/test_signing.py -q` | 0 fallos del bloque | `started_at` termina en `-04:00` | — |

### 3.2 Criterio de "esto está bien"

Una tarea está bien solo si se cumplen **todos** estos puntos:

- [ ] Las pruebas objetivo pasan.
- [ ] La suite completa no gana fallos nuevos.
- [ ] La verificación manual produce lo esperado.
- [ ] No hay secretos, rutas internas ni trazas de pila en respuestas o logs.
- [ ] No se agregaron llamadas de red ni dependencias de servicios reales a la
      suite.
- [ ] La documentación/artefacto asociado existe y es coherente.
- [ ] La tarea quedó marcada y con evidencia reproducible.

---

## 4. Plan por bloques: qué construir y cómo comprobarlo

### Bloque 0 — Línea base y protección del núcleo

**Antes de escribir código:**

```bash
git status --short
python3 -m pytest -q
python3 -m pytest tests/test_checks.py tests/test_checks_exhaustive.py \
  tests/test_verdict.py tests/test_service.py -q
```

Guardar el resultado. El núcleo determinista (controles, score, ruteo) debe
seguir verde durante todo el cambio. Cualquier fallo ahí es una regresión real.

**Hecho cuando:** existe una línea base registrada y el equipo sabe cuáles
fallos son "contrato pendiente" y cuáles serían regresiones.

---

### Bloque 1 — Contrato, estados, reloj y clasificación

**Construir:**

- `app/clock.py` con `APP_TZ` y `now_app()`; reemplazar `datetime.now(timezone.utc)`
  en `service.py`, `signing.py`, rutas y traza.
- `app/models.py`: cuatro estados, `veredicto`/`score` opcionales,
  `output.missing_info`, `error.retryable` y validador de combinaciones.
- `app/contract.py`: `classify_invocation`, `missing_business_fields`,
  `build_failed_response`, `build_needs_info_response`, constantes de códigos y
  orden canónico.
- `docs/contracts/envelope-statuses.md` con la matriz y ejemplos que validen
  contra `AuditResponse`.

**Pruebas:**

```bash
python3 -m pytest tests/test_models.py tests/test_contract.py -q
python3 -m pytest tests/test_api.py -q -k "failed or needs_info or openapi"
python3 -m pytest tests/test_integration_contract.py -q \
  -k "malformed or invalid or missing or needs_info"
```

**Verificación manual:**

```bash
curl -s -X POST http://127.0.0.1:8000/webhook/ag-aud/invoke \
  -H 'Content-Type: application/json' --data '{not-json'
# HTTP 200, status failed, error.code INVALID_REQUEST, retryable false
```

**Hecho cuando:** JSON inválido, sobre inválido y datos faltantes responden 200
con el estado correcto; `missing_info` respeta el orden canónico; las fechas de
respuesta y traza terminan en `-04:00`; la fecha de `approval_id` coincide con
la fecha local.

---

### Bloque 2 — Rutas canónicas, alias, mock, 200 universal y latencia

**Construir:**

- `app/routes.py` con los tres routers canónicos y los alias sin documentar.
- Invoke con lectura de cuerpo crudo, clasificación previa, motor síncrono en
  `run_in_threadpool` y sobre 200 en todos los caminos.
- Mock determinista con los cuatro escenarios y sin efectos secundarios.
- Manejador de excepciones que solo transforme las rutas de invoke en
  `failed/INTERNAL_ERROR`; el resto conserva el comportamiento normal.
- Middleware que emita `X-Audit-Latency-Ms` también en `failed` y `needs_info`.
- `main.py` solo ensambla; OpenAPI publica únicamente las rutas canónicas.

**Pruebas:**

```bash
python3 -m pytest tests/test_api.py tests/test_integration_contract.py -q
```

Cubren: health canónico, alias idénticos, OpenAPI, JSON malformado, cuerpo
vacío, no-objeto, campos del sobre ausentes, valores mal tipados, ausencia de
leak, `needs_info` en ambas rutas, mock por query/cuerpo, `execution_id` eco,
ausencia de checks/IA/firma/traza en el mock, `Cache-Control`, header de
latencia y excepción forzada.

**Verificación manual:**

```bash
curl -s http://127.0.0.1:8000/webhook/ag-aud/health
curl -s -o /tmp/aud.json -w '%{http_code}\n' \
  -X POST http://127.0.0.1:8000/webhook/ag-aud/invoke \
  -H 'Content-Type: application/json' --data @examples/payload.json
curl -s -X POST 'http://127.0.0.1:8000/webhook/ag-aud-mock/invoke?scenario=failed'
curl -s http://127.0.0.1:8000/openapi.json | python3 -c '
import json, sys
print(sorted(json.load(sys.stdin)["paths"]))
'
```

Esperado: `['/webhook/ag-aud/health', '/webhook/ag-aud/invoke', '/webhook/ag-aud-mock/invoke']`.

**Hecho cuando:** cualquier petición a invoke responde 200 con sobre; los alias
se comportan igual; el mock no toca el motor ni la traza; OpenAPI no publica los
alias; el header de latencia está presente en los tres escenarios.

---

### Bloque 3 — Política estricta de fallo de IA

**Construir:**

- `AiUnavailable(retryable)` y `AUDITOR_AI_FAILURE_POLICY` con default `fail`.
- En modo `fail`, timeout/429/cuota/5xx/respuesta inválida producen
  `failed/LLM_ERROR` (retryable `true`); credencial ausente produce
  `LLM_ERROR` (retryable `false`).
- En modo `fallback` (opt-in) se conserva la auditoría determinista con warning
  sanitizado.
- `AUDITOR_AI_ENABLED=false` no llama al proveedor ni emite `LLM_ERROR`.
- Mensajes sin clave, prompt, payload del proveedor ni trazas internas.

**Pruebas:**

```bash
python3 -m pytest tests/test_gemini.py tests/test_service.py -q
python3 -m pytest tests/test_integration_contract.py -q -k "ai_"
```

**Verificación manual:** con `AUDITOR_AI_ENABLED=true` y `AI_KEY` vacía, la
respuesta debe ser 200/`failed`/`LLM_ERROR`/`retryable=false`. Con una excepción
simulada del proveedor y política `fail`, 200/`failed`/`retryable=true`. Con
política `fallback`, `completed` o `rejected` más warning.

**Hecho cuando:** ningún error de IA se degrada silenciosamente en modo `fail`;
el modo `fallback` es explícito y documentado; no hay fugas de secretos.

---

### Bloque 4 — Traza persistente con respaldo local

**Construir:**

- `app/trace.py` con `TraceStore`, `JsonlTraceStore`, `PostgresTraceStore`,
  `CompositeTraceStore` y `TraceResult`; conservar lock y escritura por línea.
- Pool perezoso de `psycopg` (`min_size=0`, `max_size=5`, timeout 2 s), sin
  conexión en import ni en `/health`.
- `migrations/001_audit_trace.sql` idempotente y `scripts/init_db.py`.
- Registro para los cuatro estados, con `warnings`, `error`,
  `contract_version`, `latency_ms` y cuerpos inválidos truncados.
- Escritura *best-effort*: si PostgreSQL falla, intentar JSONL y devolver la
  respuesta original.
- `docs/operations/trace-persistence.md` coherente con la migración y
  `.env.example`.

**Pruebas:**

```bash
python3 -m pytest tests/test_trace.py tests/test_signing_trace.py -q
python3 -m pytest tests/test_integration_contract.py -q -k "trace"
```

Cubren: append, concurrencia, Unicode, una fila por invocación en los cuatro
estados, campos completos, `missing_info`, `error`, fallo de escritura que no
cambia el status, fallback PostgreSQL → JSONL y ausencia de credenciales en el
error.

**Verificación manual:** con `AUDITOR_TRACE_BACKEND=both` y un DSN inválido, la
respuesta debe seguir siendo 200 con su status original; el JSONL debe recibir
la línea. `/health` no debe abrir conexión ni escribir nada. Ejecutar
`scripts/init_db.py` dos veces sin error.

**Hecho cuando:** una invocación deja exactamente un registro íntegro; un fallo
de persistencia no rompe la respuesta; `/health` es estático; la documentación
coincide con la migración.

---

### Bloque 5 — Seguridad de configuración y arranque

**Construir:**

- Nuevas variables: `AUDITOR_ENV`, `AUDITOR_DATABASE_URL`,
  `AUDITOR_TRACE_BACKEND`, `AUDITOR_DB_STATEMENT_TIMEOUT_MS`,
  `AUDITOR_ALLOW_EPHEMERAL_TRACE`, `AUDITOR_AI_FAILURE_POLICY`,
  `AUDITOR_MOCK_ENABLED`.
- Eliminar `DEVELOPMENT_SIGNING_KEY`; `signing_key` como `SecretStr`; clave
  efímera estable por proceso fuera de producción.
- `lifespan` de producción: exigir `AUDITOR_SIGNING_KEY` y
  `AUDITOR_DATABASE_URL`, salvo `AUDITOR_ALLOW_EPHEMERAL_TRACE=true`.
- Actualizar `.env.example`, README y tabla de variables.

**Pruebas:**

```bash
python3 -m pytest tests/test_config.py tests/test_integration_security.py -q
```

Cubren: ausencia del literal de clave, `SecretStr` no visible en `repr`,
clave efímera estable, clave en blanco como ausente, warning sin clave,
enums soportados, parseo booleano, timeout positivo y fallo de arranque en
producción sin clave o sin base.

**Verificación manual:**

```bash
AUDITOR_ENV=production python3 -c 'from app.main import app; ...'
# debe fallar al iniciar sin AUDITOR_SIGNING_KEY

AUDITOR_ENV=production AUDITOR_SIGNING_KEY=test \
AUDITOR_ALLOW_EPHEMERAL_TRACE=true python3 -m uvicorn app.main:app --port 8010
# debe arrancar
```

**Hecho cuando:** no queda ninguna clave en el código; producción falla rápido
sin secreto; desarrollo funciona con clave efímera; `.env.example` documenta
todas las variables y no contiene credenciales reales.

---

### Bloque 6 — Contrato de `content_hash` v1

**Construir:**

- Constantes y fórmula v1 en `app/signing.py`, con vectores de prueba.
- `docs/contracts/content-hash-v1.md` con bytes, encoding, separadores, orden,
  firma y checklist de AG-PUB.
- `examples/content_hash_vectors.json` coherente con tests y documento.
- Documentar la verificación de firma para AG-PUB.

**Pruebas:**

```bash
python3 -m pytest tests/test_signing.py -q
python3 -m pytest tests/test_integration_artifacts.py -q -k "hash or content"
```

**Verificación manual:** recalcular el hash del payload de ejemplo con
`hashlib` y compararlo con la respuesta; recalcular la firma con `hmac` y la
clave de prueba.

**Hecho cuando:** los dos vectores del diseño coinciden; el orden de hashtags
importa; el documento, el JSON y el código dicen exactamente lo mismo.

---

### Bloque 7 — Despliegue en Render

**Construir:**

- `Dockerfile` con `python:3.12-slim`, usuario no root, sin `.env`, `$PORT`.
- `.dockerignore` que excluya secretos, `.git`, tests, cachés y `data/`.
- `render.yaml` con health check canónico y secretos `sync: false`.
- `scripts/benchmark_latency.py` con p50/p95/p99 usando
  `X-Audit-Latency-Ms`.
- `docs/operations/render-deployment.md` con variables, migración, UptimeRobot
  y alternativa Supabase/Neon.

**Pruebas:**

```bash
python3 -m pytest tests/test_integration_artifacts.py -q -k "docker or render or benchmark or migration"
```

**Verificación manual:**

```bash
docker build -t ag-aud .
docker run --rm -p 8080:8080 -e PORT=8080 -e AUDITOR_SIGNING_KEY=test ag-aud
curl -s http://127.0.0.1:8080/webhook/ag-aud/health
python3 scripts/benchmark_latency.py --url http://127.0.0.1:8080 \
  --scenario completed --requests 20
```

**Hecho cuando:** la imagen arranca con `$PORT`; el health responde sin base;
el benchmark produce percentiles; el blueprint y la documentación coinciden.

---

### Bloque 8 — Ejemplos, ficha de registro y documentación

**Construir:**

- `examples/response_completed.json`, `response_rejected.json`,
  `response_failed.json`, `response_needs_info.json`, todos válidos contra
  `AuditResponse` y con `-04:00`.
- `examples/mock_scenarios.json` o los cuatro `curl` documentados.
- `docs/entrega/registro-ag-aud.md` con versión `1.0`, URLs, latencia
  p50/p95 por modo, timeout recomendado y enlaces.
- README actualizado: rutas canónicas, alias, estados, `missing_info`,
  `retryable`, `-04:00`, mock, persistencia, latencia y desviación de stack.
- `docs/overview/project_general_overview.md` y
  `docs/agents/auditor-agente.md` solo donde cambie el contrato operativo.

**Pruebas:**

```bash
python3 -m pytest tests/test_integration_artifacts.py -q -k "example or registration or document"
python3 -m pytest tests/test_integration_security.py -q -k "readme or env_example"
```

**Verificación manual:** ejecutar los `curl` del README tal cual; cada archivo
de ejemplo debe abrir con `AuditResponse.model_validate`; cada URL de la ficha
debe responder.

**Hecho cuando:** los cuatro escenarios están publicados, la ficha tiene datos
reales medidos y ningún documento contradice la spec.

---

### Bloque 9 — Verificación integral y cierre

**Ejecutar:**

```bash
python3 -m pytest -q
python3 -m pytest --collect-only 2>/dev/null | tail -1
openspec validate align-integration-contract --strict
```

**E2E local obligatorio:** health canónico, `completed`, `rejected`, `failed`,
`needs_info`, JSON inválido, mock de los cuatro escenarios, alias, offset
`-04:00`, header de latencia y una línea de traza por invocación.

**E2E contra Render:** la misma batería contra la URL pública, incluido el mock;
confirmar que el health no consulta la base y que la traza sobrevive a un
redeploy.

**Cierre:** actualizar la ficha de registro con la URL y las latencias reales;
marcar las tareas; archivar el cambio solo cuando la suite completa esté verde y
la entrega esté publicada.

---

## 5. Trazabilidad requisito → prueba → evidencia

| Requisito (`prompt.md` / `faltantes.md`) | Implementación | Pruebas | Evidencia manual |
|---|---|---|---|
| Rutas canónicas y mock | `app/routes.py`, `app/main.py` | `test_api.py`, `test_integration_contract.py` | `curl` a las tres rutas; OpenAPI |
| Siempre HTTP 200 | `app/routes.py`, `app/contract.py` | `test_api.py`, `test_integration_contract.py` | JSON inválido y excepción forzada |
| `needs_info` + `missing_info` | `app/contract.py`, `app/models.py` | `test_models.py`, `test_contract.py`, `test_integration_contract.py` | Borrar `input.copy.caption` y ver la ruta reportada |
| `failed` + `LLM_ERROR` + `retryable` | `app/gemini.py`, `app/service.py`, `app/routes.py` | `test_gemini.py`, `test_service.py`, `test_integration_contract.py` | IA habilitada sin clave y con timeout simulado |
| Fechas `-04:00` | `app/clock.py`, `service.py`, `signing.py`, traza | `test_service.py`, `test_signing.py`, `test_integration_contract.py` | Revisar sufijo en respuesta y traza |
| Traza persistente y respaldo | `app/trace.py`, migración, `scripts/init_db.py` | `test_trace.py`, `test_signing_trace.py`, `test_integration_contract.py` | DSN inválido + JSONL; `/health` sin DB |
| Sin claves en código | `app/config.py`, `app/main.py` | `test_integration_security.py` | Arranque de producción sin clave |
| `content_hash` acordado | `app/signing.py`, documentos y vectores | `test_signing.py`, `test_integration_artifacts.py` | Recalcular hash y firma |
| Ficha de registro, latencia y versión | `docs/entrega/`, `scripts/benchmark_latency.py` | `test_integration_artifacts.py` | Benchmark y URLs públicas |
| Siete controles y score | `app/checks.py`, `app/service.py` | `test_checks*.py`, `test_verdict.py`, `test_service.py` | Comparar contra línea base |
| Despliegue Render | `Dockerfile`, `render.yaml`, docs | `test_integration_artifacts.py` | `docker build/run`, URL pública |

---

## 6. Definición de terminado

### Por tarea

- [ ] Criterio de verificación de la tarea ejecutado y verde.
- [ ] Suite completa sin fallos nuevos.
- [ ] Verificación manual registrada.
- [ ] Documentación/artefacto actualizado.
- [ ] Tarea marcada en `tasks.md` con evidencia.

### Del cambio completo

- [ ] `python3 -m pytest -q` → **621 passed** (o el total vigente, sin fallos).
- [ ] `openspec validate align-integration-contract --strict` sin errores.
- [ ] Las tres rutas canónicas y los dos alias responden como se espera.
- [ ] Los cuatro estados del contrato tienen ejemplo y prueba.
- [ ] Todas las invocaciones responden 200; ninguna devuelve 422/500 por
      validación o excepción controlada.
- [ ] Respuesta y traza con `-04:00`; una fila de traza por invocación.
- [ ] Sin secretos literales; producción falla rápido sin clave.
- [ ] Mock sin efectos secundarios y sin caché.
- [ ] Docker/Render documentados y probados; ficha con latencias reales.
- [ ] `content_hash` v1 con vectores y documento para AG-PUB.
- [ ] README y documentos coherentes con la spec y los ejemplos.

---

## 7. Errores que hay que evitar

- **Validar con Pydantic antes de clasificar:** convierte `needs_info` en `422`.
- **Capturar toda excepción como 200 fuera de invoke:** oculta fallos reales de
  otras rutas.
- **Consultar la base desde `/health`:** consume horas de Neon y puede dormir el
  servicio.
- **Hacer que la respuesta dependa de la traza:** un fallo de PostgreSQL no debe
  cambiar el veredicto.
- **Loguear la clave, el prompt o el payload del proveedor:** fuga de secretos.
- **Cambiar pesos, orden, ruteo o fórmula del hash "para que pase":** rompe el
  núcleo y el acuerdo con AG-PUB.
- **Usar `datetime.now()` sin zona o UTC:** incumple `-04:00`.
- **Tocar `.env` real o `data/` en pruebas:** contamina la suite y el repo.
- **Aceptar el mock como prueba del motor:** el mock valida el contrato, no la
  auditoría; el motor se prueba con `test_checks*` y `test_service`.
- **Cerrar un bloque solo porque "pasan mis tests":** falta la regresión
  completa y la verificación manual.

---

## 8. Orden recomendado de trabajo

1. Bloque 0: línea base.
2. Bloque 1: reloj, modelos, clasificador y documento de estados.
3. Bloque 2: rutas, mock, 200 universal, excepciones y latencia.
4. Bloque 3: política estricta de IA.
5. Bloque 4: traza persistente y migración.
6. Bloque 5: configuración segura y arranque.
7. Bloque 6: `content_hash` v1.
8. Bloque 7: Docker/Render/benchmark.
9. Bloque 8: ejemplos, registro y README.
10. Bloque 9: verificación integral y despliegue.

No avanzar al bloque siguiente si el anterior dejó fallos abiertos o si la
suite completa empeoró. El objetivo no es solo llegar a verde: es poder
demostrar, con pruebas y evidencia reproducible, **por qué** cada pieza está
bien.
