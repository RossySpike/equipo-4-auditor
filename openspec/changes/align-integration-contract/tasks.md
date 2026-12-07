# Tasks

## 1. Contrato, estados y clasificación

- [ ] 1.1 Crear `app/clock.py` con `APP_TZ = timezone(timedelta(hours=-4))` y `now_app()`, y reemplazar los `datetime.now(timezone.utc)` de `service.py`, `signing.py` y la traza; verificar con tests que `started_at`, `finished_at`, la fecha de `approval_id` y la traza terminan en `-04:00`.
- [ ] 1.2 Ampliar `app/models.py`: `status` con los cuatro valores, `output.veredicto`/`output.score` opcionales, `output.missing_info`, `error.retryable` y un validador de combinaciones status/output/error; verificar con tests de modelo para `completed`, `rejected`, `needs_info` y `failed`.
- [ ] 1.3 Crear `app/contract.py` con `classify_invocation`, `missing_business_fields`, `build_failed_response` y `build_needs_info_response`, respetando el orden canónico de `missing_info`; verificar con tests unitarios para JSON inválido, cuerpo no-objeto, versión/agente incorrectos, campo mal tipado y cada campo de negocio faltante.
- [ ] 1.4 Documentar en `docs/contracts/envelope-statuses.md` la matriz status/output/error y las rutas de `missing_info`; verificar que los ejemplos del documento validan contra `AuditResponse` con un test de lectura del archivo.

## 2. Rutas canónicas, mock y respuesta HTTP 200

- [ ] 2.1 Crear `app/routes.py` con `GET /webhook/ag-aud/health`, `POST /webhook/ag-aud/invoke`, y montar los alias `/health` y `/invoke` con `include_in_schema=False`, reutilizando los mismos handlers; verificar que ambos pares devuelven cuerpos idénticos y que `/openapi.json` solo publica las rutas canónicas.
- [ ] 2.2 Implementar la ruta de invoke con lectura de cuerpo crudo, clasificación previa, `run_in_threadpool` para el motor síncrono y sobre 200 para todos los caminos; verificar con tests HTTP que solicitud válida, JSON malformado, `contract_version` incorrecto y campos faltantes responden 200 con el status esperado.
- [ ] 2.3 Implementar `POST /webhook/ag-aud-mock/invoke` con selección de escenario por query/body, eco de `execution_id`, fixtures para los cuatro estados y valores de aprobación placeholder; verificar con tests que no se ejecutan checks, IA, firma ni traza y que cada escenario valida contra `AuditResponse`.
- [ ] 2.4 Registrar un manejador de excepciones no controladas que solo convierta fallos de las rutas de invoke en `failed/INTERNAL_ERROR` retryable y deje el resto de rutas con el comportamiento normal; verificar con un test que fuerza una excepción y comprueba HTTP 200, mensaje sanitizado y ausencia de traza de pila.
- [ ] 2.5 Añadir un middleware que mida la latencia HTTP y emita `X-Audit-Latency-Ms` en las respuestas de invoke; verificar con tests que el header es un entero no negativo y que también aparece en respuestas `failed` y `needs_info`.
- [ ] 2.6 Actualizar `app/main.py` para montar routers, middleware, handlers y el `lifespan` de validación de arranque, manteniendo `app/__init__.py.__version__` en `1.0.0`; verificar que la app arranca con la configuración de test y que OpenAPI conserva título y versión.

## 3. Política estricta de fallo de IA

- [ ] 3.1 Añadir `AiUnavailable(retryable)` y `AUDITOR_AI_FAILURE_POLICY` con default `fail`; hacer que `service.run_audit` propague el fallo en modo estricto en lugar de degradar; verificar con un `FakeAuditor` que timeout, 429 simulado, JSON inválido y credencial ausente producen `failed/LLM_ERROR` con el `retryable` correcto.
- [ ] 3.2 Implementar el modo `fallback` como opt-in explícito, conservando la auditoría determinista y la advertencia sanitizada; verificar con tests que `fallback` devuelve `completed`/`rejected` y que el modo `fail` nunca lo hace ante un error de IA.
- [ ] 3.3 Verificar que `AUDITOR_AI_ENABLED=false` no emite `LLM_ERROR` ni realiza llamadas al proveedor; ejecutar la suite existente de `tests/test_gemini.py` con el fixture autouse de aislamiento.
- [ ] 3.4 Asegurar que los mensajes de `LLM_ERROR` no incluyen `AI_KEY`, prompts, payload del proveedor ni trazas internas; verificar con un test que busca la clave y fragmentos del prompt en el cuerpo y en los logs capturados.

## 4. Traza persistente y respaldo local

- [ ] 4.1 Refactorizar `app/trace.py` a `TraceStore`/`JsonlTraceStore`/`CompositeTraceStore` con `TraceResult`, conservando el lock y la escritura atómica por línea; verificar que los tests actuales de concurrencia, Unicode y append siguen pasando.
- [ ] 4.2 Implementar `PostgresTraceStore` con `psycopg` y pool perezoso (`min_size=0`, `max_size=5`, timeout de 2 s), sin abrir conexión en import ni en `/health`; verificar con un doble de prueba que la conexión solo se crea en el primer `append`.
- [ ] 4.3 Añadir `migrations/001_audit_trace.sql` y `scripts/init_db.py` idempotente con la tabla e índices del diseño; verificar ejecutándolo dos veces contra una base de prueba o un contenedor PostgreSQL y comprobando que no falla.
- [ ] 4.4 Persistir la traza de los cuatro estados, incluidos cuerpos inválidos truncados y `needs_info`, con `warnings`, `error`, `contract_version` y `latency_ms`; verificar con tests que cada estado deja exactamente una fila/registro con esos campos.
- [ ] 4.5 Hacer la escritura best-effort: si PostgreSQL falla, intentar JSONL, registrar el error y devolver la respuesta original; verificar con un store que lanza excepción y comprobar HTTP 200, status intacto y advertencia/log sin credenciales.
- [ ] 4.6 Documentar en `docs/operations/trace-persistence.md` el esquema, la migración, las variables, Supabase Session Pooler, la advertencia de horas de Neon y la regla de no consultar la base desde `/health`; verificar que el documento coincide con la migración y `.env.example`.

## 5. Seguridad de configuración

- [ ] 5.1 Añadir a `Settings` las variables `AUDITOR_ENV`, `AUDITOR_DATABASE_URL`, `AUDITOR_TRACE_BACKEND`, `AUDITOR_DB_STATEMENT_TIMEOUT_MS`, `AUDITOR_ALLOW_EPHEMERAL_TRACE`, `AUDITOR_AI_FAILURE_POLICY` y `AUDITOR_MOCK_ENABLED` con defaults y validación; verificar con tests de configuración para cada default y override.
- [ ] 5.2 Eliminar `DEVELOPMENT_SIGNING_KEY`, convertir la clave en `SecretStr`, generar una clave efímera por proceso fuera de producción y exigir `AUDITOR_SIGNING_KEY` en producción; verificar con tests que no queda ningún literal de clave, que la clave efímera es estable dentro del proceso y que producción sin clave falla al arrancar.
- [ ] 5.3 Implementar el `lifespan` de producción que exige clave de firma y `AUDITOR_DATABASE_URL` salvo `AUDITOR_ALLOW_EPHEMERAL_TRACE=true`; verificar arranque exitoso con las variables completas y fallo con mensaje claro cuando falta cada una.
- [ ] 5.4 Actualizar `.env.example` y la tabla de variables del README con todas las variables nuevas, marcando secretos y valores de producción; verificar que no contiene credenciales reales y que las variables documentadas existen en `Settings`.

## 6. Contrato de `content_hash`

- [ ] 6.1 Fijar en `app/signing.py` las constantes y la fórmula v1 (`asset_url + "\n" + caption + "\n" + ",".join(hashtags)`, UTF-8, sin normalización) y añadir vectores de prueba; verificar con tests los dos vectores del diseño y la invariancia de orden de hashtags.
- [ ] 6.2 Crear `docs/contracts/content-hash-v1.md` con fórmula, encoding, separadores, orden, vectores y checklist de firma de AG-PUB; verificar que los valores de los vectores coinciden con los tests y con `examples/content_hash_vectors.json`.
- [ ] 6.3 Documentar la firma `HMAC-SHA256(signing_key, content_hash)` y el procedimiento de verificación para AG-PUB; verificar con un test que recalcula hash y firma desde el payload de ejemplo.

## 7. Despliegue en Render

- [ ] 7.1 Crear `Dockerfile` con `python:3.12-slim`, usuario no root, instalación de `requirements.txt`, `CMD` que use `${PORT:-8000}` y sin copiar `.env`; verificar con `docker build` y un arranque local en un puerto alternativo.
- [ ] 7.2 Crear `.dockerignore` y `render.yaml` con servicio Docker free, `healthCheckPath: /webhook/ag-aud/health`, variables secretas `sync: false` y comando de arranque por `$PORT`; verificar que el blueprint valida y que el health check no consulta la base.
- [ ] 7.3 Crear `scripts/benchmark_latency.py` que mida p50/p95/p99 contra una URL y escenario, usando `X-Audit-Latency-Ms`; verificar ejecutándolo contra el servicio local en modo determinista, IA y mock.
- [ ] 7.4 Documentar en `docs/operations/render-deployment.md` los pasos de despliegue, variables de producción, migración de base, UptimeRobot y la alternativa Supabase/Neon; verificar que los comandos y nombres de variables coinciden con el `render.yaml` y el README.
- [ ] 7.5 Desplegar en Render, aplicar la migración y verificar la URL pública `*.onrender.com` con el health canónico y una invocación real; registrar la URL y la fecha en la ficha de entrega.

## 8. Ejemplos, registro y documentación de integración

- [ ] 8.1 Crear `examples/response_completed.json`, `response_rejected.json`, `response_failed.json` y `response_needs_info.json` con los cuatro escenarios completos y timestamps `-04:00`; verificar que cada archivo valida contra `AuditResponse` y que `failed` incluye `LLM_ERROR`/`retryable`.
- [ ] 8.2 Crear `examples/mock_scenarios.json` o documentar en el README los cuatro `curl` del mock; verificar que cada comando devuelve el escenario esperado contra el servicio local.
- [ ] 8.3 Crear `docs/entrega/registro-ag-aud.md` con versión `1.0`, URL base, URL del mock, URL del health, latencia p50/p95 por modo, timeout recomendado, enlaces a ejemplos y estado de despliegue; verificar que todas las URLs responden y que la latencia registrada proviene del benchmark.
- [ ] 8.4 Actualizar el README con rutas canónicas, alias, estados, `missing_info`, `retryable`, `-04:00`, mock, despliegue, persistencia, latencia y la desviación explícita de stack (FastAPI en lugar de n8n); verificar que los ejemplos `curl` documentados se ejecutan tal cual.
- [ ] 8.5 Actualizar `docs/overview/project_general_overview.md` y `docs/agents/auditor-agente.md` solo donde el contrato operativo cambie (rutas, estados, timestamps, mock); verificar que no contradicen la spec ni los ejemplos.

## 9. Verificación integral

- [ ] 9.1 Ejecutar `python3 -m pytest -q` y confirmar que toda la suite, incluidos los tests nuevos de contrato, rutas, mock, IA, traza, configuración y hash, pasa sin llamadas de red reales.
- [ ] 9.2 Ejecutar `openspec validate align-integration-contract --strict` y resolver todos los errores y advertencias.
- [ ] 9.3 Ejecutar una prueba E2E local con `curl` contra las rutas canónicas y los alias: health, completed, rejected, failed, needs_info, JSON inválido y mock; verificar HTTP 200, timestamps `-04:00`, cabecera de latencia y una fila de traza por invocación.
- [ ] 9.4 Ejecutar la misma prueba E2E contra la URL pública de Render, incluido el mock, y confirmar que el health responde sin tocar la base y que la traza queda persistida tras un redeploy.
- [ ] 9.5 Revisar la ficha de registro contra los valores reales medidos y actualizar latencias, URL y versión antes de cerrar la entrega.

## Workflow follow-up

- Revisar los artefactos y, cuando se solicite explícitamente, iniciar el flujo de aplicación.
- Archivar el cambio después de implementar, probar y cumplir los requisitos de revisión.
