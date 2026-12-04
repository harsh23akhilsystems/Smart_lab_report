# Security & Privacy

Lab reports are sensitive health data (PHI). Design target: India's DPDP Act 2023 principles (consent, purpose
limitation, minimisation, erasure) and HIPAA-style safeguards.

## Data inventory

| Data | Where | Protection |
|---|---|---|
| Uploaded report files | `uploads/` (dev) / S3 (prod) | Fernet (AES-128-CBC + HMAC) encryption at rest, random object keys, no public ACL |
| Doctor signature images | same store | encrypted |
| Patient details, results, advice | DB | Postgres with disk encryption in prod, TLS connection; SQLite is dev only |
| Generated PDFs | not stored by default | Rendered on demand and streamed; optional short-lived cache |
| Secrets | `.env.local` / secret manager | Never committed, never logged, `SecretStr` in code |

## Controls

1. **Transport:** HTTPS only in production (HSTS). Secure, `httponly`, `samesite=lax` cookies.
2. **Access control:** `require_role()` on every route plus an object-level ownership check. Report IDs are unguessable UUIDs, but they are never treated as authorisation.
3. **Downloads:** `/report/{id}/download` (after an access check) issues a signed 5-minute link `/files/report/{token}`
   (`itsdangerous`), which also must be opened by the same signed-in user. There is no static path to `uploads/`;
   uploaded files are never served back to the browser.
4. **PDF rendering:** the print HTML is rendered in-process and passed to Playwright with `set_content` (CSS
   inlined), so the renderer never calls back into the app and needs no extra credentials.
5. **Consent:** wizard step 1 requires an explicit checkbox before upload. `Patient.consent_at` is stored, and uploads are refused without it.
6. **Minimisation for AI:** only de-identified clinical data goes to Groq (see `specs/ai-consultation.md` §2). Raw text sent for structuring goes through `deidentify.py` first. The AI provider (OpenAI by default) is a third-party processor, which the consent text discloses.
7. **Rate limiting:** `slowapi` per client IP: upload 10/min, generate and regenerate 5/min, login/register 5/min, PDF export 6/min.
8. **Upload hardening:** magic-byte checks, a 15 MB limit, rejection of encrypted or malformed PDFs, image decompression-bomb guard (`Image.MAX_IMAGE_PIXELS`), and processing in a worker with timeouts.
9. **Templates:** Jinja autoescape everywhere. AI and doctor text is never `|safe`. CSP header:
   `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'`.
   Inline *styles* are allowed (server-rendered SVG uses `style="fill:var(--color-…)"`); inline *scripts* are not.
   Page data for scripts is passed via `<script type="application/json">` with Jinja `tojson`.
10. **CSRF:** token on all state-changing form posts.
11. **Logging:** structured logs with request ID, user ID, route, status and latency. **Never** log report contents, extracted text, AI prompts or outputs, file names, patient names or secrets. Error tracebacks are scrubbed of local variables.
12. **Audit:** append-only `AuditLog` for prescription, approval, advice-edit, value-change and deletion events.
13. **Dependencies:** pinned in `uv.lock`, with `uv pip audit`/`pip-audit` in CI.

## Retention & deletion

- Patients (and admins) can delete a report. This removes the files from storage, the DB rows and any cached PDFs immediately.
- Default retention: files 1 year after last access (configurable), then purged by a scheduled job. Audit logs are kept 7 years without PHI.
- AI provider (OpenAI / Groq): requests contain no direct identifiers. Check the provider's data-retention terms before production use.

## Secrets checklist

- [ ] `.env.local` is in `.gitignore` (done)
- [ ] `SECRET_KEY` and `FILE_ENCRYPTION_KEY` are required when `APP_ENV=production` (the app refuses to start without them)
- [ ] `GROQ_API_KEY` never appears in templates, responses or logs (a test greps rendered pages for `gsk_`)
- [ ] Rotate keys on staff departure. A Fernet `MultiFernet` supports key rotation.

## Incident response

Suspected exposure: revoke sessions (rotate `SECRET_KEY`), rotate the Groq key, review the audit logs, and notify the affected patients per DPDP requirements.
