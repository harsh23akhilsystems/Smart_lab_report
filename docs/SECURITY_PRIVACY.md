# Security & Privacy

Lab reports are sensitive health data (PHI). Design target: India's DPDP Act 2023 principles (consent, purpose
limitation, minimisation, erasure) and HIPAA-style safeguards.

## Data inventory

| Data | Where | Protection |
|---|---|---|
| Uploaded report files | Not stored. Read in memory, then discarded | Nothing is kept on disk or in MongoDB |
| Patient details, results, advice | MongoDB | Encrypted storage engine / disk encryption, TLS and authentication (`MONGODB_URL` with user + `tls=true`) in prod |
| Generated PDFs | not stored by default | Rendered on demand and streamed; optional short-lived cache |
| Secrets | `.env.local` / secret manager | Never committed, never logged, `SecretStr` in code |

## Controls

1. **Transport:** HTTPS only in production (HSTS). Plain HTTP is refused (API) or redirected (pages), so the TLS proxy must set `X-Forwarded-Proto` and overwrite any value the client sent. Secure, `httponly`, `samesite=lax` cookies.
2. **Access control:** `require_role()` on every route plus an object-level ownership check. Report IDs are unguessable UUIDs, but they are never treated as authorisation.
3. **Downloads:** `/report/{id}/download` (after an access check) issues a signed 5-minute link `/files/report/{token}`
   (`itsdangerous`), which also must be opened by the same signed-in user. There is no static path to report files;
   uploaded files are never kept, so none can be served back.
4. **PDF rendering:** the print HTML is rendered in-process and passed to Playwright with `set_content` (CSS
   inlined), so the renderer never calls back into the app and needs no extra credentials.
5. **Consent:** wizard step 1 requires an explicit checkbox before upload. `Patient.consent_at` is stored, and uploads are refused without it.
6. **Minimisation for AI:** only de-identified clinical data goes to the AI provider (Anthropic) (see `specs/ai-consultation.md` §2). Raw text sent for structuring goes through `deidentify.py` first. The AI provider (Anthropic) is a third-party processor, which the consent text discloses.
7. **Rate limiting:** `slowapi` per client (API key or signed-in user, else IP; login always by IP), in process memory: all of `/api/v1` 120/min, upload 10/min, generate and regenerate 5/min, login/register 5/min, PDF export 6/min.
8. **Upload hardening:** magic-byte checks, a 15 MB limit, rejection of encrypted or malformed PDFs, image decompression-bomb guard (`Image.MAX_IMAGE_PIXELS`), and processing in a worker with timeouts.
9. **Templates:** Jinja autoescape everywhere. AI and doctor text is never `|safe`. CSP header:
   `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'`.
   Inline *styles* are allowed (server-rendered SVG uses `style="fill:var(--color-…)"`); inline *scripts* are not.
   Page data for scripts is passed via `<script type="application/json">` with Jinja `tojson`.
10. **CSRF:** token on all state-changing requests made with the browser session. Requests with `X-API-Key` need none: they never use the session.
11. **API responses:** allowlisted models only (`src/app/routers/api/schemas.py`). Model, provider, token counts, prompt version, upstream ids, stack traces and paths never leave the server; `tests/unit/test_api_contract.py` checks every endpoint. Unknown routes answer like real ones (401 signed out, 404 signed in). CORS is off unless `CORS_ORIGINS` lists sites. API keys are stored only as SHA-256 hashes (`API_KEYS`).
11a. **Logging:** phone numbers, emails and the patient names of the current request are masked, query strings are dropped. Structured logs with request ID, user ID, route, status and latency. **Never** log report contents, extracted text, AI prompts or outputs, file names, patient names or secrets. Error tracebacks are scrubbed of local variables.
12. **API inspector (development only):** with `AI_INSPECTOR` =true (off by default), the report page
    has a right-side drawer showing each AI call's real HTTP exchange, live while it runs: method, endpoint, request
    headers, the request body (the de-identified input only), status code, response time, `request-id`, and the raw
    response or error (validation errors included). Credential headers (`authorization`, `x-api-key`, cookies,
    tokens) are masked before they are stored; no part of the key is kept. It adds no API call (the same request is
    read through the SDK's raw response). Kept in process memory only (last 30 reports, 2 hours), never logged or
    stored. With real sign-in only staff, doctors and admins see it (a response can hold doctor-only notes).
    Production refuses to start with it on.
12a. **"Request & Response" panel (all environments, staff and admin only):** a separate, allowlisted record of each AI
    step (`src/app/services/ai/monitoring/activity.py`). No provider, usage or instruction details; the patient's name, phone numbers and
    emails are masked; a word that names our internals is shown as `[hidden]`. Deleted with the report.
12b. **Hospitals (`specs/hospitals.md`):** staff and doctors see only reports of their own hospitals (and
    reports made without a hospital); a hospital or report outside their scope answers 404. Only admins
    verify accreditation, and reports print only verified, unexpired accreditation. Logos are re-encoded
    PNGs; certificates are served only to those who may edit the hospital, as a download, with
    `Content-Security-Policy: sandbox`. PDF previews stay in process memory for 5 minutes and answer only
    the user who built them.
13. **Audit:** no audit log is kept (removed at the owner's request, 2026-12-08). Approval and advice changes are visible in the report's own fields.
14. **Dependencies:** pinned in `uv.lock`, with `uv pip audit`/`pip-audit` in CI.

## Retention & deletion

- Patients (and admins) can delete a report. This removes its values, advice and the report row immediately, and any cached PDFs.
- Uploaded files are never kept, so there is no file retention period.
- AI provider (Anthropic): requests contain no direct identifiers. Check the provider's data-retention terms before production use.

## Secrets checklist

- [ ] `.env.local` is in `.gitignore` (done)
- [ ] `SECRET_KEY` is required when `APP_ENV=production` (the app refuses to start without it)
- [ ] `ANTHROPIC_API_KEY` never appears in templates, responses or logs (a test greps rendered pages for `sk-ant-`)
- [ ] Rotate keys on staff departure. A Fernet `MultiFernet` supports key rotation.

## Incident response

Suspected exposure: revoke sessions (rotate `SECRET_KEY`), rotate the Anthropic key, review the database records, and notify the affected patients per DPDP requirements.
