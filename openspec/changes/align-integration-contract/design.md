# Design

## Context

See `proposal.md` for motivation. The current service is a single FastAPI application with two routes (`/health`, `/invoke`), Pydantic request validation that produces `422`, UTC timestamps, a per-request `Settings` object, a best-effort JSONL trace, and an AI adapter that degrades any Gemini failure to the deterministic audit.

The existing deterministic pipeline must be preserved: seven checks in fixed order, fixed weights, score `100 - Σ weight`, severe-failure rule, `return_to` priority `AG-EST → AG-BOR → AG-COP`, `hallazgos`, `data_sources`, `approval_id`, `content_hash`, and HMAC signature. The contract additions wrap that pipeline; they do not replace it.

Integration constraints from `prompt.md` that shape this design:

- Canonical routes under `/webhook/ag-aud*` and a mock that responds without external dependencies.
- Every invocation answers HTTP 200 with the contract envelope; the outcome is carried by `status`.
- Four statuses: `completed`, `needs_info`, `rejected`, `failed`.
- AI failures produce `failed` with `LLM_ERROR` and `retryable: true`.
- Timestamps serialize with `-04:00`.
- No credentials or signing keys in source code.
- Render free plan runs the service 24/7; keep-alive must not consume Neon compute.
- The registration sheet needs version, URLs, latency, and example responses.

## Goals / Non-Goals

**Goals:**

- Add a contract boundary that classifies every request into exactly one of the four statuses before strict audit validation.
- Preserve the existing deterministic audit and its response shape for `completed` and `rejected`.
- Make `needs_info`, `failed`, `LLM_ERROR`, `retryable`, `missing_info`, `-04:00`, and latency observable and testable.
- Persist traces durably in PostgreSQL without making the response depend on database availability.
- Leave the service deployable as a single stateless container on Render, with a static health check.
- Produce the artifacts the orchestrator needs to register AG-AUD: mock, examples, registration sheet, benchmark.

**Non-Goals:**

- Migrating the agent to n8n. The prompt explicitly allows another stack when the contract and routes are respected; the existing FastAPI implementation is retained and the deviation is documented.
- Replacing deterministic checks with model output.
- Changing score weights, check names, routing priority, hash algorithm, or signature algorithm.
- Multi-tenant credentials, secret rotation, or per-request database transactions.
- Real-time streaming, async background queues, or a second service.

## Decisions

### 1. Keep one FastAPI app and add canonical routers

Add an `APIRouter(prefix="/webhook/ag-aud")` for health/invoke and an `APIRouter(prefix="/webhook/ag-aud-mock")` for the mock. Keep the legacy `/health` and `/invoke` handlers as `include_in_schema=False` aliases that call the same functions.

Rationale:

- Zero migration risk for the 486 existing tests and any consumer already using `/invoke`.
- One container, one port, one deployment.
- The OpenAPI document advertises only the canonical routes, so the orchestrator sees the agreed contract.

Alternatives considered:

- Migrating to n8n: loses the tested deterministic engine, introduces workflow JSON maintenance, and does not solve the contract issues by itself.
- Rewriting the app under a new `/webhook`-only service: creates two deployables and unnecessary operational surface.

### 2. Parse raw requests and classify before Pydantic validation

The invoke handler receives `Request`, reads the raw body, parses JSON, and runs a `classify_invocation` function. Only after the classification passes does it build the strict `AuditRequest` model and call the audit service.

Pipeline:

```text
HTTP body
  │
  ├─ not JSON / not an object ............ failed INVALID_REQUEST (retryable=false)
  ├─ envelope/type/version/agent error ... failed INVALID_REQUEST (retryable=false)
  ├─ missing business fields ............. needs_info + output.missing_info
  ├─ strict validation error ............. failed INVALID_REQUEST (retryable=false)
  └─ valid audit request
        ├─ AI disabled .................. run deterministic audit
        ├─ AI enabled + provider error ... failed LLM_ERROR (retryable=true)
        ├─ AI enabled + no credential .... failed LLM_ERROR (retryable=false)
        └─ AI enabled + success .......... run reconciled audit
```

Classification order matters:

1. **Syntax**: body must be a JSON object.
2. **Envelope**: `contract_version`, `execution_id`, `step`, `iteration`, `agent_id`, `input` must be present with the right primitive types; `contract_version` must be `"1.0"` and `agent_id` must be `"AG-AUD"`.
3. **Business completeness**: detect missing business paths before strict model construction so missing fields become `needs_info`, not `INVALID_REQUEST`.
4. **Strict validation**: remaining type/value errors are `INVALID_REQUEST`.

Required business paths, in canonical order:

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

If `input` is absent, all four sections are reported, in order. `input.context_pack` must be an object, but may be empty; an empty context is auditable (and will likely fail checks) rather than missing.

`output.missing_info` is a `list[str]` of machine-readable JSON paths. The orchestrator maps paths to WhatsApp questions. Example:

```json
["input.brief.objetivo", "input.copy.caption"]
```

Rationale:

- Native FastAPI body validation cannot distinguish "missing business data" from "malformed contract"; it returns `422` for both.
- Raw parsing gives one deterministic classifier that is directly unit-testable.
- The strict `AuditRequest` model remains the source of truth for the audit engine.

Alternatives considered:

- A fully optional `RawAuditRequest` Pydantic model: still needs a second classification pass and makes OpenAPI less honest.
- Catching `RequestValidationError` globally: cannot reliably recover the raw body or distinguish field categories, and yields brittle `loc` parsing.

### 3. Extend the response model with decision-neutral output

`AuditOutput` keeps all existing fields and adds `missing_info: list[str]`. `veredicto` and `score` become nullable **only for non-decision statuses**:

```python
class AuditOutput(BaseModel):
    veredicto: Literal["APROBADO", "RECHAZADO"] | None
    score: int | None = Field(default=None, ge=0, le=100)
    checks: list[CheckResult] = Field(default_factory=list)
    hallazgos: list[Hallazgo] = Field(default_factory=list)
    return_to: Literal["AG-EST", "AG-BOR", "AG-COP"] | None = None
    approval_id: str | None = None
    content_hash: str | None = None
    content_signature: str | None = None
    missing_info: list[str] = Field(default_factory=list)
```

`AuditError` gains `retryable: bool = False`. The `status` literal becomes:

```python
Literal["completed", "needs_info", "rejected", "failed"]
```

A response-level validator enforces the combinations:

| `status` | `output.veredicto` | `output.score` | `output.missing_info` | `error` |
| --- | --- | --- | --- | --- |
| `completed` | `APROBADO` | integer | `[]` | `null` |
| `rejected` | `RECHAZADO` | integer | `[]` | `null` |
| `needs_info` | `null` | `null` | non-empty | `null` |
| `failed` | `null` | `null` | `[]` | non-null |

Existing `completed`/`rejected` consumers see the same fields plus an empty `missing_info`. Strict consumers that reject unknown fields can ignore it, but the registration sheet documents the addition.

Alternative considered: make `output` nullable for `failed`/`needs_info`. Rejected because the contract shows `output` as part of the envelope and the orchestrator already traverses `output`; keeping it present with null decision fields is easier to consume.

### 4. Centralize envelope construction and error codes

A new `app/contract.py` owns:

- `classify_invocation(payload) -> Classification`
- `missing_business_fields(payload) -> list[str]`
- `build_failed_response(...)`, `build_needs_info_response(...)`
- `MISSING_INFO_ORDER` and error-code constants

The service still builds `completed`/`rejected` responses. Failure and needs-info envelopes are built by the contract layer so they work even when the strict request model cannot be built.

Error codes:

| Code | Retryable | Trigger |
| --- | --- | --- |
| `INVALID_REQUEST` | `false` | Malformed JSON, non-object body, wrong version/agent, wrong field type, missing envelope field |
| `LLM_ERROR` | `true` | Provider timeout, 429, quota, 5xx, blocked or unparseable response |
| `LLM_ERROR` | `false` | AI enabled but `AI_KEY` missing or blank |
| `INTERNAL_ERROR` | `true` | Unhandled exception after the invoke route accepted the request |

Messages are sanitized: no API keys, prompts, raw provider payloads, stack traces, or internal paths. Details go to server logs with `execution_id`.

Synthetic identifiers: if a request cannot supply a non-empty `execution_id`, the failed envelope uses `execution_id: "UNKNOWN"` and adds a warning. This keeps the envelope schema valid; the orchestrator cannot correlate it, but the request was already invalid.

### 5. Wrap unhandled failures at the invoke boundary

Most invalid requests are handled by raw parsing, so `RequestValidationError` is not on the normal path. For genuinely unexpected exceptions, register an `Exception` handler that only converts exceptions for the two invoke paths (`/webhook/ag-aud/invoke`, `/invoke`); other paths keep normal framework behavior.

```python
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    if request.url.path not in INVOKE_PATHS:
        return await http_exception_handler(request, HTTPException(500))
    return JSONResponse(
        status_code=200,
        content=build_failed_response(
            execution_id=request.state.execution_id or "UNKNOWN",
            code="INTERNAL_ERROR",
            retryable=True,
            started_at=getattr(request.state, "started_at", now_app()),
        ).model_dump(mode="json"),
    )
```

`request.state.execution_id` and `request.state.started_at` are set as soon as the body is parsed. The handler logs the exception with `logger.exception`, never returns the traceback.

Trace write failures are not exceptions in the response path: `TraceWriter.append` catches and returns a `TraceResult` with per-backend errors. The route logs them and leaves the audit response untouched.

### 6. Strict AI failure policy by default

`AUDITOR_AI_FAILURE_POLICY` controls behavior when AI is enabled and the provider fails:

- `fail` (default): raise `AiUnavailable(retryable=...)`; the route builds `failed/LLM_ERROR`.
- `fallback`: keep the current deterministic fallback and append a warning. This is an explicit, documented deviation available for demos and local development.

Missing credential when `ai_enabled=true` is a configuration failure → `LLM_ERROR`, `retryable=false`, no provider call.

Rationale:

- The orchestrator's contract explicitly expects `failed/LLM_ERROR` for 429/timeout.
- The deterministic engine remains available for deployments that disable AI (`AUDITOR_AI_ENABLED=false`), which is the normal production mode.
- `fallback` preserves the resilience behavior for teams that prefer availability over strict status semantics, but it is opt-in.

Alternatives considered:

- Always keep fallback: violates the integration contract and hides provider incidents.
- Always fail even when AI is disabled: makes deterministic operation impossible.

### 7. Use a fixed UTC-04:00 clock

Add `APP_TZ = timezone(timedelta(hours=-4))` and `now_app()`; replace every `datetime.now(timezone.utc)` in service, signing, trace, and route code. Serialize with `isoformat(timespec="seconds")` to avoid microseconds while keeping ISO-8601.

`approval_id` uses `now_app().strftime("%Y%m%d")`, so the date matches the local calendar date.

Rationale:

- The contract asks for `-04:00`, not "Caracas time via a tz database". A fixed offset is exact for Venezuela (no DST) and avoids `ZoneInfo` availability differences in slim containers.
- Existing tests compare parsed datetimes, not raw strings, so most assertions remain valid; new tests assert the exact suffix.

Alternative considered: `ZoneInfo("America/Caracas")`. It works on `python:3.12-slim` only with tzdata installed; the fixed offset has no extra dependency and always renders `-04:00`.

### 8. Trace persistence behind a store interface

Introduce `app/trace.py` as a small store layer:

```python
@dataclass(frozen=True)
class TraceResult:
    written: bool
    errors: list[str]

class TraceStore(Protocol):
    def append(self, record: dict[str, Any]) -> None: ...

class JsonlTraceStore:
    ...

class PostgresTraceStore:
    ...

class CompositeTraceStore:
    """Writes to each backend in order; succeeds if at least one works."""
```

Settings:

| Variable | Default | Purpose |
| --- | --- | --- |
| `AUDITOR_TRACE_BACKEND` | `jsonl` | `jsonl`, `postgres`, or `both` |
| `AUDITOR_TRACE_PATH` | `data/audit_trace.jsonl` | Local JSONL path |
| `AUDITOR_DATABASE_URL` | unset | PostgreSQL DSN (Supabase Session Pooler or Neon) |
| `AUDITOR_DB_STATEMENT_TIMEOUT_MS` | `2000` | Bounds the trace write latency |
| `AUDITOR_ALLOW_EPHEMERAL_TRACE` | `false` in production | Allows JSONL-only production deployment |

PostgreSQL table:

```sql
CREATE TABLE IF NOT EXISTS audit_trace (
    id              BIGSERIAL PRIMARY KEY,
    execution_id    TEXT        NOT NULL,
    iteration       INTEGER,
    step            INTEGER,
    agent_id        TEXT        NOT NULL,
    contract_version TEXT       NOT NULL,
    status          TEXT        NOT NULL,
    input_payload   JSONB       NOT NULL,
    output_payload  JSONB       NOT NULL,
    data_sources    JSONB       NOT NULL DEFAULT '[]'::jsonb,
    warnings        JSONB       NOT NULL DEFAULT '[]'::jsonb,
    error           JSONB,
    started_at      TIMESTAMPTZ NOT NULL,
    finished_at     TIMESTAMPTZ NOT NULL,
    latency_ms      INTEGER     NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS audit_trace_execution_id_idx
    ON audit_trace (execution_id);
CREATE INDEX IF NOT EXISTS audit_trace_created_at_idx
    ON audit_trace (created_at DESC);
```

Connection handling:

- `psycopg` v3 with `psycopg_pool.ConnectionPool`, created lazily on first write.
- `min_size=0`, `max_size=5`, `timeout=2`, `connect_timeout=5`, and `options="-c statement_timeout=2000"`.
- Supabase: Session Pooler on port `5432` with `sslmode=require` (IPv4-compatible from Render). Neon: use the pooled connection string and accept the compute-hour trade-off.
- Migration is an idempotent SQL file applied by `scripts/init_db.py`; startup does not run DDL.

Record shape:

```json
{
  "execution_id": "EXE-0007",
  "iteration": 1,
  "step": 5,
  "agent_id": "AG-AUD",
  "contract_version": "1.0",
  "status": "completed",
  "input_payload": {"...": "..."},
  "output_payload": {"...": "..."},
  "data_sources": [],
  "warnings": [],
  "error": null,
  "started_at": "2026-12-06T21:00:00-04:00",
  "finished_at": "2026-12-06T21:00:00-04:00",
  "latency_ms": 42
}
```

For invalid JSON, `input_payload` stores `{"raw_body": "<body>", "parse_error": "invalid_json"}`. Raw bodies are truncated to a bounded size (for example 64 KiB) to avoid unbounded rows.

Why synchronous best-effort instead of a background task: the trace is part of the audit evidence; returning before it is written risks losing the record on process death. A 2-second statement timeout bounds the impact on latency, and the JSONL fallback covers database outages. `/health` never instantiates the pool, so UptimeRobot cannot burn Neon compute.

Alternative considered: asynchronous queue/background task. It lowers latency but violates the "trace survives the request" expectation and complicates test determinism.

### 9. Production configuration guards and no hardcoded key

Remove `DEVELOPMENT_SIGNING_KEY` from `app/config.py`.

- `AUDITOR_ENV` = `development` (default), `test`, or `production`.
- In `production`, a `lifespan` startup check requires `AUDITOR_SIGNING_KEY`; if missing, the app raises a configuration error and Render marks the deploy unhealthy. This is intentional: signing with a public key is worse than failing fast.
- In `production`, require `AUDITOR_DATABASE_URL` unless `AUDITOR_ALLOW_EPHEMERAL_TRACE=true`.
- Outside production, if no key is configured, generate one ephemeral key once per process with `secrets.token_hex(32)`, log a warning, and use it for `resolved_signing_key`. No literal secret remains in the repository.
- Store the signing key as `SecretStr`; expose only through `get_secret_value()` at the signing call.
- Add a warning to responses only in non-production when the ephemeral key is used; never include the key.

Alternative considered: generate the dev key per request. Rejected because signatures would change between calls and AG-PUB could not verify a retry.

### 10. Mock endpoint returns fixtures, not audits

`POST /webhook/ag-aud-mock/invoke`:

- Accepts an optional JSON body and optional query parameter `scenario`.
- Resolves the scenario from `?scenario=`, then body `scenario`, then body `mock_scenario`, then `completed`.
- Echoes `execution_id` if the body provides a non-empty string; otherwise uses `MOCK-<scenario>-<short id>`.
- Returns canonical envelopes for `completed`, `rejected`, `failed`, and `needs_info`.
- Uses static check/evidence text and placeholder approval values (`APP-MOCK-*`, 64 zeros for hash/signature) so no crypto operation runs.
- Does not call `run_checks`, `run_audit`, Gemini, the database, or the trace writer.
- Sets `Cache-Control: no-store`.

The mock stays enabled in production through `AUDITOR_MOCK_ENABLED=true`; it exposes only canned data and is the URL the orchestrator uses for integration tests.

### 11. Latency is measured twice, for two consumers

- `LatencyHeaderMiddleware` measures total HTTP wall-clock time and sets `X-Audit-Latency-Ms` on invoke responses.
- The audit service measures its own `finished_at - started_at` for the trace record.
- `scripts/benchmark_latency.py --url ... --scenario ... --requests N` reports p50, p95, and p99 using the same headers.
- The registration sheet records:
  - deterministic audit (AI disabled),
  - AI-assisted audit (when enabled),
  - mock endpoint,
  - recommended orchestrator timeout (for example, `max(p95 × 2, 5s)`).

Rationale: a header is available to the orchestrator and to the benchmark without parsing the body; the trace keeps its own measurement independent of reverse-proxy overhead.

### 12. Versioned content-hash contract with test vectors

Keep the current formula as `content_hash` v1:

```text
UTF-8( asset_url + "\n" + caption + "\n" + ",".join(hashtags) )
SHA-256 → 64 lowercase hex characters
```

No trimming, Unicode normalization, or hashtag reordering is applied; the order supplied by AG-COP is authoritative.

Add `docs/contracts/content-hash-v1.md` with:

- exact byte construction and encoding,
- test vectors,
- signature formula `HMAC-SHA256(signing_key, content_hash)`,
- sign-off checklist for AG-PUB.

Vectors:

| Case | Input | Expected SHA-256 |
| --- | --- | --- |
| A | `https://cdn.example.com/posts/liquidacion.jpg`, `¡Este fin de semana tu rutina se renueva! 20% OFF en ropa deportiva. Visita la tienda.`, `["#Deporte","#Oferta","#FinDeSemana"]` | `59926a1669265fc7e93841c07c9b1d03dabf0c7675636effd4fe64450b1f85c3` |
| B | `https://cdn.example.com/posts/foo.jpg`, `Hola`, `[]` | `46c0970acedf2124f72f63569b4f78f3ab085a1b6a04b6678007854756fd0f60` |

If AG-PUB does not accept v1, the change is isolated to `signing.py`, the vectors, and the registration sheet; the response schema does not change. A future v2 should add an explicit version field rather than silently changing the digest.

### 13. Deployment artifacts

- `Dockerfile` based on `python:3.12-slim`, non-root user, no secrets copied.
- `CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]`.
- `render.yaml` with a free Docker web service, `healthCheckPath: /webhook/ag-aud/health`, and secret env vars marked `sync: false`.
- `.dockerignore` excludes `.env`, `.git`, tests, caches, and `data/`.
- `scripts/init_db.py` applies the SQL migration idempotently.
- `scripts/benchmark_latency.py` measures p50/p95/p99.
- UptimeRobot monitors the static health route every 5 minutes.
- If Neon is used, pause the keep-alive when not testing; Supabase Session Pooler is the preferred 24/7 backend because its free plan does not suspend for compute hours.

## Risks / Trade-offs

- **Breaking 422 consumers** → The change is intentional and documented; legacy routes keep the same paths, and the registration sheet includes the four example responses.
- **`missing_info` is an additive field** → Consumers that reject unknown fields must be updated; the field is empty for all decision statuses.
- **Raw-body parsing bypasses FastAPI's automatic schema** → OpenAPI request schema is attached manually and contract tests assert the classifier for every branch.
- **Always-200 hides infrastructure errors** → Server logs include status, error code, latency, and `execution_id`; the registration sheet tells the orchestrator to inspect `status`.
- **Database latency or outage** → 2-second statement timeout, connection pool, JSONL fallback, and a response that never depends on the trace.
- **Supabase/Neon connection limits** → `min_size=0`, `max_size=5`, lazy pool, no DB access on `/health`.
- **Container start failure on missing production secret** → Render health check fails and the deploy is visibly unhealthy instead of signing with a known key. The README lists the required variables.
- **AI provider 429 on the free tier** → Strict `LLM_ERROR/retryable=true` lets the orchestrator retry with backoff; deterministic mode remains available.
- **Mock drift from the real contract** → Mock fixtures are validated by the same Pydantic response model and covered by contract tests.
- **Content-hash disagreement with AG-PUB** → v1 vectors and a sign-off document isolate the decision to one module; a v2 requires an explicit version.
- **Fixed `-04:00` offset** → Correct for Venezuela today; if the political timezone changes, one constant changes and tests assert the new offset.
- **Trace volume growth** → Add retention notes and indexes; a future change can add partitioning or archival.

## Migration Plan

1. Add the contract models, clock, error codes, and classifier; keep the deterministic service untouched behind them.
2. Add canonical routers, legacy aliases, mock, exception handling, and latency middleware.
3. Switch the AI failure policy to strict and add `fallback` as opt-in.
4. Add the trace store abstraction, PostgreSQL implementation, migration, and JSONL fallback.
5. Add production configuration guards and remove the hardcoded signing key.
6. Add Docker/Render artifacts, examples, registration sheet, hash agreement, and benchmark.
7. Update tests and the main spec; run `openspec validate --strict` and the full pytest suite.
8. Deploy to Render with the production environment variables, run the benchmark against the public URL, and publish the registration sheet with the real latency values.

Rollback:

- Set `AUDITOR_AI_FAILURE_POLICY=fallback` and `AUDITOR_TRACE_BACKEND=jsonl` to restore the previous resilience behavior without a code change.
- Set `AUDITOR_MOCK_ENABLED=false` to remove the mock.
- Reverting the code restores `/invoke` behavior, but the canonical routes and 200-envelope behavior are the integration target and should not be rolled back independently.

## Open Questions

- AG-PUB sign-off on `content_hash` v1. The exact formula, encoding, separator, and hashtag order are proposed here with vectors; if AG-PUB rejects them, only `signing.py`, the vectors, and the registration sheet change.
- Whether the orchestrator prefers `output.missing_info` as JSON paths or human-readable labels. This design uses paths because they are stable and machine-actionable; labels can be added later without breaking the list.
- Whether production should be allowed to run with JSONL-only traces. The default design requires PostgreSQL in production; `AUDITOR_ALLOW_EPHEMERAL_TRACE=true` is the explicit escape hatch for demos.
