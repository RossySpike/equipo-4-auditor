# Spec Delta

## ADDED Requirements

### Requirement: Canonical integration and mock routes

The service SHALL expose the canonical integration routes `GET /webhook/ag-aud/health`, `POST /webhook/ag-aud/invoke`, and `POST /webhook/ag-aud-mock/invoke` under the undocumented legacy aliases `/health` and `/invoke`.

#### Scenario: Canonical health route

- **WHEN** a client sends `GET /webhook/ag-aud/health`
- **THEN** the service responds with HTTP 200 and a JSON body whose `status` is `"ok"` and whose `agent_id` is `"AG-AUD"`

#### Scenario: Canonical invoke route

- **WHEN** a client sends a valid JSON v1.0 envelope to `POST /webhook/ag-aud/invoke`
- **THEN** the service processes the audit and responds with the contract envelope

#### Scenario: Legacy aliases remain available

- **WHEN** a client sends `GET /health` or `POST /invoke`
- **THEN** the service responds exactly as it does on the corresponding canonical route

### Requirement: Deterministic mock endpoint

The mock endpoint SHALL return a valid contract envelope without executing audit checks, invoking an AI provider, or writing to the persistent trace.

#### Scenario: Mock scenario selection

- **WHEN** a client calls `POST /webhook/ag-aud-mock/invoke` with `scenario` equal to `completed`, `rejected`, `failed`, or `needs_info`
- **THEN** the service returns HTTP 200 with a deterministic envelope for that scenario, echoing a supplied `execution_id` when present

#### Scenario: Mock default scenario

- **WHEN** the mock endpoint is called without a `scenario` value or with an unknown value
- **THEN** the service returns the `completed` scenario with `veredicto` `"APROBADO"`

#### Scenario: Mock has no side effects

- **WHEN** the mock endpoint processes a request
- **THEN** no audit check, AI call, signature operation, or trace write occurs

### Requirement: Missing business information returns needs_info

The service SHALL return `status: "needs_info"` with HTTP 200 when the request is structurally parseable but lacks business data required to audit, listing every missing field path in `output.missing_info`.

#### Scenario: Missing input section

- **WHEN** the request omits `input.brief`, `input.borrador`, `input.copy`, or `input.context_pack`
- **THEN** the response has `status: "needs_info"` and `output.missing_info` contains the missing section path

#### Scenario: Missing required business field

- **WHEN** the request omits `input.brief.objetivo`, `input.brief.audiencia`, `input.borrador.asset_url`, or `input.copy.caption`
- **THEN** the response has `status: "needs_info"` and `output.missing_info` contains that field path

#### Scenario: Missing information shape

- **WHEN** the service returns `status: "needs_info"`
- **THEN** `output.veredicto` and `output.score` are `null`, `output.return_to` and the approval fields are `null`, `output.checks` and `output.hallazgos` are empty lists, and `error` is `null`

### Requirement: AI provider failure returns failed with retryable

When AI review is enabled, the service SHALL return `status: "failed"` with `error.code: "LLM_ERROR"` instead of a partial or degraded audit if the provider times out, rejects the credential, exceeds quota, is blocked, or returns an unusable payload.

#### Scenario: Transient provider failure

- **WHEN** an enabled AI review raises a timeout, rate-limit, quota, connectivity, or malformed-response error
- **THEN** the service responds with HTTP 200, `status: "failed"`, `error.code: "LLM_ERROR"`, `error.retryable: true`, and `output.veredicto` `null`

#### Scenario: Missing AI credential while enabled

- **WHEN** AI review is enabled but no credential is configured
- **THEN** the service responds with HTTP 200, `status: "failed"`, `error.code: "LLM_ERROR"`, and `error.retryable: false`

#### Scenario: Deterministic mode is unaffected

- **WHEN** AI review is disabled
- **THEN** the service performs the deterministic audit and never emits `LLM_ERROR`

#### Scenario: Explicit deterministic fallback

- **WHEN** the deployment sets the AI failure policy to fallback
- **THEN** the service uses the deterministic audit and adds a warning that AI review was unavailable, documenting the deviation from the default failure policy

### Requirement: Contract validation failures return failed

The service SHALL return HTTP 200 with `status: "failed"` and a retryable flag for requests that reach an invoke route but cannot be interpreted as a JSON v1.0 envelope.

#### Scenario: Malformed JSON body

- **WHEN** the request body is not valid JSON or is not a JSON object
- **THEN** the service responds with HTTP 200, `status: "failed"`, `error.code: "INVALID_REQUEST"`, and `error.retryable: false`

#### Scenario: Unsupported contract or wrong agent

- **WHEN** the envelope declares a `contract_version` other than `"1.0"` or an `agent_id` other than `"AG-AUD"`
- **THEN** the service responds with HTTP 200, `status: "failed"`, `error.code: "INVALID_REQUEST"`, and `error.retryable: false`

#### Scenario: Structurally invalid field value

- **WHEN** a present field has the wrong type or an invalid value that is not a missing business field
- **THEN** the service responds with HTTP 200, `status: "failed"`, `error.code: "INVALID_REQUEST"`, and `error.retryable: false`

### Requirement: Unexpected internal failure envelope

The service SHALL convert any unhandled exception occurring after an invoke request is accepted into an HTTP 200 contract envelope with `status: "failed"` and a retryable error.

#### Scenario: Internal exception

- **WHEN** an unexpected exception occurs while processing an invocation
- **THEN** the service responds with HTTP 200, `status: "failed"`, `error.code: "INTERNAL_ERROR"`, `error.retryable: true`, and no internal details or secrets in the message

#### Scenario: Trace write failure

- **WHEN** persisting the audit trace fails
- **THEN** the audit response is still returned with its original status and HTTP 200, and the failure is logged without exposing credentials

### Requirement: Timestamps use the -04:00 offset

The service SHALL generate `started_at`, `finished_at`, `approval_id` dates, and trace timestamps with the fixed UTC-04:00 offset.

#### Scenario: Envelope timestamps

- **WHEN** any invocation produces a response envelope
- **THEN** `started_at` and `finished_at` are ISO-8601 timestamps whose serialized offset is `-04:00`

#### Scenario: Approval date

- **WHEN** an approval identifier is generated
- **THEN** its `YYYYMMDD` component corresponds to the UTC-04:00 calendar date

### Requirement: Secure signing configuration

The service SHALL not contain a hardcoded production signing key, MUST require `AUDITOR_SIGNING_KEY` in production, and SHALL use an ephemeral random key outside production when the variable is absent.

#### Scenario: Production without signing key

- **WHEN** the environment is production and `AUDITOR_SIGNING_KEY` is missing or blank
- **THEN** the service fails to start with a clear configuration error instead of signing with a known key

#### Scenario: Development without signing key

- **WHEN** the environment is not production and `AUDITOR_SIGNING_KEY` is missing
- **THEN** the service starts with an ephemeral random key, emits a warning, and never exposes the key in responses or logs

#### Scenario: Configured signing key

- **WHEN** `AUDITOR_SIGNING_KEY` is configured
- **THEN** approvals are signed with that key and the key never appears in responses or traces

### Requirement: Response latency measurement

The service SHALL measure the wall-clock duration of each invocation and expose it in the response headers and the trace record.

#### Scenario: Latency header

- **WHEN** an invocation response is returned
- **THEN** it includes an `X-Audit-Latency-Ms` header with a non-negative integer

#### Scenario: Latency in trace

- **WHEN** a trace record is persisted
- **THEN** it contains `latency_ms` equal to the difference between `finished_at` and `started_at` in milliseconds

## MODIFIED Requirements

### Requirement: JSON v1.0 invocation contract

The service SHALL accept audit invocations at `POST /webhook/ag-aud/invoke` and the legacy `POST /invoke` using the section JSON v1.0 envelope, and SHALL return an HTTP 200 contract envelope for every request that reaches those routes, including requests that cannot be processed.

#### Scenario: Valid audit invocation

- **WHEN** a request contains `contract_version` `"1.0"`, `agent_id` `"AG-AUD"`, a non-empty `execution_id`, `step`, `iteration`, and an `input` with `brief`, `borrador`, `copy`, and `context_pack`
- **THEN** the service responds with HTTP 200 and a response envelope containing `contract_version`, `execution_id`, `agent_id`, `status`, `output`, `data_sources`, `warnings`, `error`, `started_at`, and `finished_at`

#### Scenario: Unsupported contract version

- **WHEN** a request declares a `contract_version` other than `"1.0"`
- **THEN** the service responds with HTTP 200, `status: "failed"`, and `error.code: "INVALID_REQUEST"` without executing any audit check

#### Scenario: Wrong agent identifier

- **WHEN** a request declares an `agent_id` other than `"AG-AUD"`
- **THEN** the service responds with HTTP 200, `status: "failed"`, and `error.code: "INVALID_REQUEST"` without executing any audit check

#### Scenario: Non-JSON body

- **WHEN** a request body is empty, malformed, or not a JSON object
- **THEN** the service responds with HTTP 200, `status: "failed"`, and `error.code: "INVALID_REQUEST"`

### Requirement: Liveness endpoint

The service SHALL expose a health endpoint at `GET /webhook/ag-aud/health`, with `GET /health` as a legacy alias, so the orchestrator and the keep-alive monitor can verify availability without touching the database.

#### Scenario: Health check

- **WHEN** a client sends `GET /webhook/ag-aud/health`
- **THEN** the service responds with HTTP 200 and a JSON body whose `status` is `"ok"` and whose `agent_id` is `"AG-AUD"`

#### Scenario: Legacy health check

- **WHEN** a client sends `GET /health`
- **THEN** the service responds with the same body and status as the canonical health route

#### Scenario: Health does not consume database compute

- **WHEN** the health endpoint is called
- **THEN** the service returns without opening a database connection and without writing a trace record

### Requirement: Audit trace persistence

The service SHALL persist one trace record per invocation, including invalid and needs-information invocations, in PostgreSQL and SHALL keep a local JSONL backup when configured; a persistence failure MUST NOT change the response body or status.

#### Scenario: Trace written after audit

- **WHEN** an invocation completes, is rejected, fails, or returns needs-information
- **THEN** the configured persistent store contains one record with the execution identifier, iteration, step, agent identifier, input payload, output payload, data sources, warnings, error, status, start and finish timestamps, and `latency_ms`

#### Scenario: Database unavailable

- **WHEN** the PostgreSQL trace write fails or times out
- **THEN** the service still returns the original HTTP 200 response, attempts the JSONL backup, and logs the persistence failure without credentials

#### Scenario: Trace failure does not change status

- **WHEN** every trace backend fails
- **THEN** the response keeps the audit result and status produced by the service

### Requirement: Approval identifier and signed content hash

On approval the service SHALL generate a unique `approval_id`, compute a SHA-256 `content_hash` over the canonical concatenation of `asset_url`, `caption`, and ordered hashtags, and produce an HMAC-SHA256 signature that a publisher can verify.

#### Scenario: Signed approval

- **WHEN** the verdict is `APROBADO`
- **THEN** `output.approval_id` matches `APP-<YYYYMMDD>-<8 hexadecimal characters>`, `output.content_hash` is a 64-character lowercase hexadecimal SHA-256 digest, and `output.content_signature` is a valid HMAC-SHA256 of that digest using the configured signing key

#### Scenario: Rejected content is not approved

- **WHEN** the verdict is `RECHAZADO`
- **THEN** `approval_id`, `content_hash`, and `content_signature` are `null`

#### Scenario: Hash determinism

- **WHEN** the same `asset_url`, `caption`, and ordered hashtag list are audited twice
- **THEN** both evaluations produce the same `content_hash`
