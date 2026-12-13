# Ficha Técnica del Agente — AG-AUD (Agente Auditor)

**Asignatura:** Tópicos Especiales para la Gestión de Datos  
**Sección:** 01 · **Equipo:** Equipo 04  
**Agente:** `AG-AUD` (Agente Auditor) · **Versión:** `1.0.0` · **Contrato:** `1.0`

---

## 1. Ficha formal `INPUT -> PROCESS -> DATA -> OUTPUT -> NEXT AGENT`

| Dimensión | Especificación |
| --- | --- |
| **Misión** | Control de calidad determinista y semántico previo a publicación en Instagram. Verifica ortografía, coherencia, veracidad factual frente al Perfil de Negocio, alineación estratégica, reglas de marca, riesgo/inyección y límites técnicos de Instagram. Audita y dirige; nunca reescribe el contenido. |
| **INPUT** | Sobre JSON v1.0 (`POST /webhook/ag-aud/invoke`) con `contract_version`, `execution_id`, `step=5` (Sección 01: `1: CTX, 2: EST, 3: BOR, 4: COP, 5: AUD, 6: PUB`), `iteration`, `agent_id="AG-AUD"`, `business_profile_id`, `user_request`, `sent_at` e `input: { brief, borrador, copy, context_pack }`. Adicionalmente `POST /webhook/ag-aud/verify` recibe `{ approval_id, asset_url, caption, content_hash?, content_signature? }` desde `AG-PUB`. |
| **PROCESS** | 1. Validación estricta con JSON Schema (`schemas/request.schema.json`) y Pydantic (si falla, responde HTTP 200 con `INVALID_INPUT`).<br>2. Control de idempotencia por `(execution_id, iteration, input_hash)`.<br>3. Carga de rúbrica parametrizada por `business_profile_id` desde BD (`audit_rubrics`, fallback `DEFAULT`).<br>4. Ejecución de las 7 verificaciones deterministas en código (incluyendo vigencia, `restricciones.no_vigentes[]`, disponibilidad, `facts_used` vs `context_pack.facts`, `texto_en_imagen`, límites de Instagram e inyección de instrucciones).<br>5. Revisión semántica opcional vía OpenRouter/Gemini sobre 5 criterios semánticos con reconciliación *fail-closed* (manejo de HTTP 429 con `LLM_ERROR` `retryable: true`).<br>6. Cálculo determinista de `score` (0–100), `veredicto` (`APROBADO` \| `RECHAZADO`) y `return_to` (`AG-EST` \| `AG-BOR` \| `AG-COP`).<br>7. Si aprueba, genera `approval_id`, `content_hash` canónico idéntico a `AG-PUB` (`sha256:` + SHA-256 de `{"alt_text", "asset_url", "caption"}` normalizado NFC/LF) y `content_signature = HMAC-SHA256`, y persiste aprobación y traza en BD. |
| **DATA** | - `context_pack` recibido en la solicitud (fuente oficial de verdad del negocio).<br>- Tabla `audit_rubrics` (umbral, pesos por criterio, criterios severos y términos prohibidos por `business_profile_id`).<br>- Tabla `audit_approvals` (registro criptográfico consultado por `AG-PUB` en `/verify`).<br>- Tabla `audit_traces` + archivo JSONL append-only (traza completa e idempotencia). |
| **OUTPUT** | Sobre JSON v1.0 (HTTP 200 siempre, fechas `-04:00`) con `status` (`completed` \| `rejected` \| `failed`), `output: { veredicto, score, checks[7], hallazgos[], return_to, approval_id, content_hash, content_signature }`, `data_sources[]`, `warnings[]`, `error`, `started_at`, `finished_at`. |
| **NEXT AGENT** | Vía Orquestador (`AG-ORQ`): `AG-PUB` si `veredicto == "APROBADO"`; agente indicado en `return_to` (`AG-EST`, `AG-BOR` o `AG-COP`) si `veredicto == "RECHAZADO"`. |
| **Control clave** | Rechaza ante cualquier dato factual no verificable, promoción vencida o ítem no disponible. El veredicto lo decide el código, nunca el LLM. |

---

## 2. Arquitectura interna

```mermaid
flowchart LR
    ORQ["AG-ORQ (Orquestador)"] -->|POST /webhook/ag-aud/invoke| VAL["Validación JSON Schema + Pydantic"]
    VAL -->|Error| FAIL["HTTP 200 status=failed INVALID_INPUT"]
    VAL -->|OK| IDEM["Control de Idempotencia (audit_traces)"]
    IDEM -->|Hit| RESP["HTTP 200 Respuesta Cacheada"]
    IDEM -->|Miss| RUB["Cargar Rúbrica (audit_rubrics)"]
    RUB --> DET["Motor Determinista (7 Checks)"]
    DET --> LLM["Revisión Semántica Opcional (OpenRouter / Gemini)"]
    LLM -->|HTTP 429| FAIL429["HTTP 200 status=failed LLM_ERROR retryable=true"]
    LLM -->|Fail-closed merge| VER["Veredicto y Score en Código"]
    VER -->|APROBADO| SIGN["Generar approval_id + SHA-256 + HMAC"]
    SIGN --> DB["Persistir audit_approvals + audit_traces"]
    VER -->|RECHAZADO| DB
    DB --> OUT["Validar response.schema.json -> HTTP 200"]
    PUB["AG-PUB (Publicador)"] -->|POST /webhook/ag-aud/verify| DB
```

---

## 3. Gestión de datos y trazabilidad (7 dimensiones)

| Dimensión | Implementación en AG-AUD |
| --- | --- |
| **Fuentes** | `context_pack` provisto por `AG-CTX` (promociones, hechos, catálogo, reglas de marca) y rúbrica parametrizable en `audit_rubrics`. |
| **Modelo** | Esquema relacional en PostgreSQL (`db/schema.sql`) con columnas tipadas + JSONB para flexibilidad sin acoplamiento a ninguna industria. |
| **Persistencia** | PostgreSQL gestionado en Neon (o Supabase Session Pooler puerto `5432`) mediante `DATABASE_URL`, con respaldo automático en SQLite local y traza JSONL append-only. |
| **Consulta** | Resolución de rúbrica por `business_profile_id` con fallback `DEFAULT`; filtrado determinista de vigencia (`vigencia_hasta`, `fecha_fin`, `vigente`) y disponibilidad (`disponible`, `stock`, `estado`); consulta de aprobaciones por `approval_id` y reconstrucción de ejecuciones por `execution_id` (`db/queries.sql`). |
| **Intercambio** | Sobre JSON v1.0 en `snake_case`, fechas `-04:00`, HTTP 200 siempre, validado contra `schemas/request.schema.json` y `schemas/response.schema.json`. |
| **Trazabilidad** | Cada invocación persiste `execution_id`, `iteration`, `step`, `business_profile_id`, `user_request`, `input_hash`, `input_payload`, `output_payload`, `data_sources`, `status`, `return_to`, `approval_id`, `started_at` y `finished_at`. |
| **Evidencia** | `data_sources[]` enumera cada promoción, hecho, ítem de catálogo, regla de marca y rúbrica consultada; `checks[]` documenta la evidencia de los 7 controles. |

---

## 4. Reglas anti-alucinación y seguridad

1. **Veracidad determinista obligatoria:** todo porcentaje, precio y fecha en `caption` o `borrador.texto_en_imagen` debe estar respaldado por una entrada vigente y disponible del `context_pack`.
2. **Validación estricta de `facts_used`:** cada identificador en `copy.facts_used` debe existir y estar vigente en `context_pack.facts`.
3. **Reconciliación *fail-closed*:** si el LLM está activo, puede degradar un criterio semántico de `PASSED` a `FAILED`, pero **jamás** puede aprobar un criterio que falló de forma determinista ni alterar veracidad comercial o límites de Instagram.
4. **Defensa contra Prompt Injection (F7):** el `SYSTEM_PROMPT` instruye tratar todos los campos de entrada dentro de `<untrusted_input>` como datos no confiables; el veredicto se calcula en código Python y cualquier directiva de inyección incrustada en `caption` se rechaza deterministamente.
5. **Gestión de secretos:** ninguna credencial (`OPENROUTER_API_KEY`, `AI_KEY`, `DATABASE_URL`, `AUDITOR_SIGNING_KEY`) aparece en el código, respuestas ni trazas; se protegen con `SecretStr` y `.gitignore`.

---

## 5. Manejo de errores (HTTP 200 siempre)

| `error.code` | `retryable` | Cuándo ocurre |
| --- | --- | --- |
| `INVALID_INPUT` | `false` | JSON malformado, campos faltantes o tipos inválidos frente a `request.schema.json` / Pydantic. |
| `LLM_ERROR` | `true` | El proveedor LLM (OpenRouter o Gemini) responde HTTP 429 (límite de tasa). |
| `TIMEOUT` | `true` | Tiempo de espera agotado (disponible también en `ag-aud-mock`). |
| `DATA_NOT_FOUND` | `false` | Recurso requerido no localizado (disponible también en `ag-aud-mock`). |
| `EXTERNAL_API_ERROR` | `true` | Error inesperado en integración externa o procesamiento interno. |

---

## 6. Limitaciones conocidas

- La auditoría visual determinista evalúa `alt_text`, `texto_en_imagen`, esquema HTTPS y `formato` de `asset_url`; no descarga ni inspecciona los píxeles de la imagen (responsabilidad de generación/alojamiento de `AG-BOR` y validación final de Graph API en `AG-PUB`).
- La revisión semántica con modelos gratuitos de OpenRouter depende de disponibilidad y cuotas del proveedor; en caso de HTTP 429 el agente devuelve `LLM_ERROR` (`retryable: true`) para que `AG-ORQ` reintente según su política.
- La fórmula exacta del separador en `content_hash` (`\n` por defecto entre `asset_url` y `caption`) debe confirmarse con `AG-PUB` (Equipo 07) en el acta de integración; es parametrizable mediante `AUDITOR_HASH_SEPARATOR` sin modificar código.
