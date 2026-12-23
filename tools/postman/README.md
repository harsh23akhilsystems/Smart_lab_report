# Smart Lab Intelligence: Postman collection

Postman files for the Smart Lab Intelligence API (`/api/v1`), plus the health, sign-in and file-download
routes it depends on.

| File | What it is |
| --- | --- |
| `Smart_Lab_Intelligence.postman_collection.json` | 38 requests in 10 folders, with test scripts and example responses (Postman Collection v2.1) |
| `Smart_Lab_Intelligence.postman_environment.json` | Environment *Smart Lab Intelligence - Local*: `base_url`, `api_key`, `login_email`, `login_password` |
| `README.md` | This guide |

Every request was checked against the code (`src/app/routers/`, `src/app/routers/api/`, `src/app/core/security.py`). The whole
collection was also run against the app, in order, with a throwaway MongoDB database and no AI key. All 101
tests passed (95 of 95 when run with an API key only, without folder 01). The saved example responses come from that run.

## 1. Import

1. In Postman choose **Import**, then select both JSON files in this folder.
2. In the environment selector (top right), choose **Smart Lab Intelligence - Local**.
3. Set the environment values (next section). Fill in **Current value** only: Postman does not sync or
   export current values, so secrets stay on your machine.

## 2. Environment variables

| Variable | Example | Required | Notes |
| --- | --- | --- | --- |
| `base_url` | `http://localhost:8000` | yes | The server, with no trailing slash. `make dev` serves port 8000. |
| `api_key` | `slr_…` | yes, for `/api/v1` | Secret. Sent as `X-API-Key`. See section 3. |
| `login_email` | a user's email | only for folder 01 | Used for browser-session sign-in. |
| `login_password` | | only for folder 01 | Secret. |

The test scripts fill these **collection variables** as you go; you do not set them yourself: `report_id`,
`hospital_id`, `accreditation_id`, `confirmed_rows`, `report_url`, `quick_report_url`,
`preview_page_path`, `pdf_path`, `asset_path`, `csrf_token`.

None of the files contains a key, password or patient data. Never commit an environment file that has
real values in it.

## 3. Authentication

The project supports two kinds of sign-in. The collection uses the API key by default.

### API key (default, for `/api/v1`)

The collection's **Authorization** setting sends `X-API-Key: {{api_key}}` on every request. A key:

- works **only on paths that start with `/api/v1`**. Other routes ignore it.
- acts as the user it was made for, with that user's role. The roles section below lists what each role
  can call.
- skips the CSRF check.
- never falls back to the session: a wrong key gets 401 even when a session cookie is present. An
  **empty** `X-API-Key` header counts as a wrong key too.

How a server admin makes a key (the user must already exist):

```bash
make api-key EMAIL=staff.user@example.com
# prints the key once (give it to the client), and the line to add to API_KEYS in .env.local:
#   staff.user@example.com=<sha256 of the key>
# several keys: comma separated. Restart the server after changing API_KEYS.
```

Only the key's hash is stored on the server. Paste the key into `api_key` (current value).

### Browser session (folder 01, optional)

You need a session for the routes **outside** `/api/v1`, because an API key does not work there:

- PDF download
- print-preview images
- hospital logos and certificates

1. **Get sign-in page**: stores the form's CSRF token.
2. **Sign in**: uses `login_email` and `login_password`. Postman keeps the session cookie.
3. **Get CSRF token for API calls**: stores the signed-in session's token in `csrf_token`.

With a session and an API key both set, `/api/v1` requests use the key and the file routes use the
session cookie. That is how the folder 05 PDF and preview requests return 200.

To call `/api/v1` with the session only, with no key:

- set the collection's Authorization to **No Auth**;
- enable the `X-CSRF-Token: {{csrf_token}}` header (included but disabled) on each POST, PUT and DELETE.

Without the token the server answers 403 "Security token expired. Reload the page."

**Development mode `AUTH_DISABLED=true`:** you are signed in automatically as the local patient, and
`/login` redirects to `/`. Folder 01 does not apply. Use an API key, or the web app's "View as" switcher,
to act as another role.

### Roles

| Role | Can call |
| --- | --- |
| patient | Own reports: quick report, create/update/upload/generate/delete, print. Hospital list (empty). Catalog and problems. |
| staff | Everything a patient can, for their hospitals' reports, plus: regenerate advice, advice review, AI activity, create and edit hospitals, logos, accreditations, print formats. |
| doctor | Read-only on their hospitals' reports: list, print preview and PDF link, regenerate advice, advice review; hospital details and print format. Doctors cannot create, change, upload to, generate or delete reports (404), and cannot see AI activity (403). |
| admin | Everything, including **Verify accreditation**, which is admin only. |

A report or hospital the caller may not see answers **404** (not 403), so IDs cannot be probed. The
wrong role on an allowed resource answers 403 FORBIDDEN.

## 4. Running the requests

Run the folders **in order** (Collection Runner, or one by one). Each test script stores the ID the next
request needs.

| Folder | Requests |
| --- | --- |
| 00 Health | `GET /healthz` (no auth) |
| 01 Browser session (optional) | sign-in page, sign in, CSRF token |
| 02 Reference data | catalog, problems |
| 03 Quick report (one step) | from a file, from typed values |
| 04 Reports (step by step) | create → list → get → update → upload → confirm values → generate → regenerate advice → review → AI activity |
| 05 Printing and PDF | print preview → preview image → PDF link → PDF download |
| 06 Hospitals and branding | list, create (with logo and certificate), get, update, logo, accreditation, verify (admin), print format get and save, logo download |
| 07 Advice review (clinicians) | review advice for values |
| 08 Error examples | 401, 400, 404 |
| 09 Clean up | delete report, sign out (session only; its test is skipped without folder 01) |

To run every folder with the Collection Runner, use an **admin** key: some requests need staff or admin
rights. Collection Runner does not upload files unless the file paths resolve (section 5).

### Response format and tests

Every `/api/v1` answer uses the same envelope:

```json
{ "requestId": "req_…", "status": "success", "data": { … }, "meta": { "apiVersion": "v1", "timestamp": "…" } }
{ "requestId": "req_…", "status": "error", "error": { "code": "VALIDATION_ERROR", "message": "…", "details": [ { "field": "age", "issue": "…" } ] }, "meta": { … } }
```

| Error code | HTTP | When |
| --- | --- | --- |
| `VALIDATION_ERROR` | 400 | Invalid body; unknown field (all bodies refuse unknown fields); file too large or of the wrong type |
| `UNAUTHORIZED` | 401 | No valid key or session |
| `FORBIDDEN` | 403 | Wrong role, or a missing CSRF token in session mode |
| `NOT_FOUND` | 404 | Unknown ID or path, out-of-scope resource, wrong method |
| `CONFLICT` | 409 | Idempotency-Key reused for a different request, or the first request is still running |
| `PROCESSING_FAILED` | 422 | The file could not be read; the report cannot be generated |
| `RATE_LIMITED` | 429 | Too many requests |
| `SERVICE_UNAVAILABLE` | 503 | The AI is needed but not available |
| `INTERNAL_ERROR` | 500 | Unexpected error |

The test scripts check:

- the status code;
- the envelope (`status`, `requestId`, `meta.apiVersion`, `data`);
- the main `data` fields of each endpoint.

They also store IDs for the next request. Each `X-Request-Id` response header matches the body's
`requestId`; quote it when reporting a problem.

JSON fields are **camelCase**.

### Optional headers

- `Idempotency-Key` (included, disabled, on every `/api/v1` POST): enable it to make retries safe.
  - Value: 8-128 letters, digits, `-` or `_`; `{{$guid}}` makes a new one each send.
  - Repeating a request with the same key returns the first **successful** answer, with header
    `Idempotent-Replay: true`.
- `X-CSRF-Token`: session mode only (see above).

## 5. File uploads

The upload requests point at sample files that are already in the repository:

| Request | Field | Default file |
| --- | --- | --- |
| Quick report from a file | `file` | `tests/fixtures/reports/sample-lab.pdf` |
| Upload lab file | `file` | `tests/fixtures/reports/sample-lab.pdf` |
| Create hospital | `hospitalLogo`, `certificate0` | `sample-lab.png`, `sample-lab.pdf` |
| Upload logo | `file` | `tests/fixtures/reports/sample-lab.png` |
| Add accreditation | `certificate` | `tests/fixtures/reports/sample-lab.pdf` |

The paths are relative. Postman finds them only if its **working directory** (Settings → General) is the
project folder. Otherwise choose the file again in each request's **Body → form-data** tab.

Limits enforced by the server:

| Upload | Types | Max size |
| --- | --- | --- |
| Lab report | PDF, JPG, PNG (checked by content, not by name) | `MAX_UPLOAD_MB`, default 15 MB |
| Logo | PNG, JPG (re-encoded as PNG) | 2 MB |
| Certificate | PDF, PNG, JPG | 5 MB |

Uploaded lab reports are read in memory and **never stored**; only the values read from them are saved.
Use test files only, never a real patient's report.

## 6. Things to know

- **Paid AI calls.** With `ANTHROPIC_API_KEY` set on the server, these requests call the AI:
  - Quick report
  - Upload lab file (for lines the built-in reader cannot read)
  - Generate report
  - Regenerate advice
  - Review advice for values

  Each call uses tokens. Without a key, the server uses its built-in reader and the reviewed standard
  advice, and **Review advice for values** answers 503.
- **Advice review (`GET …/review`) answers 404** when no review is stored for the report's advice:
  - the evaluation is off (`AI_EVAL_ENABLED=false`);
  - there is no AI key;
  - or the review could not run.

  Both outcomes are accepted by its test.
- **Confirm values replaces every row** of the report with the rows you send.
- **Delete report** (folder 09) cannot be undone.
- **Accreditation** is always saved as `SELF_DECLARED` and printed on reports only after an admin sets it
  to `VERIFIED`, after checking the certificate. Use fictional hospitals in tests: never real names,
  logos or certificate numbers.
- **Rate limits** (per key or user; per IP when signed out). The `RATE_LIMIT_*` limits can be set on the
  server:

  | Limit | Applies to |
  | --- | --- |
  | 120/minute | all of `/api/v1` (`RATE_LIMIT_API`) |
  | 5/minute | quick report, generate, regenerate advice, reviews (`RATE_LIMIT_GENERATE`) |
  | 10/minute | upload (`RATE_LIMIT_UPLOAD`) |
  | 5/minute | sign in (`RATE_LIMIT_LOGIN`) |
  | 10/minute | print preview |
  | 6/minute | PDF download |
  | 20/hour | create hospital |
  | 30/hour | logo upload and add accreditation |

  The Collection Runner can hit the 5/minute limit if folders 03 and 04 run quickly one after the other;
  add a delay between requests if you get 429.
- **PDF link** expires after 5 minutes and works only for the user who created it, with that user's
  browser session.
- **CORS** is off unless the server sets `CORS_ORIGINS`. Postman does not need it.
- **API docs:** `/api/docs` and `/api/openapi.json` exist only when `APP_ENV=development`. The contract
  lives in `docs/openapi.yaml`.

## 7. Not in this collection

These routes exist but serve HTML pages or browser form posts, not an API:

- the React home screen `/`, `/reports`, `/report/{id}` and its print views;
- `/doctor/*`, `/hospitals/*` admin pages, `/lis/*`, `/admin/parameters`;
- `/register`, `/switch-role` (development);
- `/demo/sample-report` (`DEMO_MODE` only);
- the form copies `POST /api/reports/{id}/delete` and `/regenerate-advice`.

They need a browser session and CSRF form fields; use the web app for them.

## 8. Uncertain or environment-dependent behaviour

- **Response bodies that need the AI** (the stored review; `POST /reviews` with a configured AI) were not
  captured, because the check ran without an AI key. Their fields follow the OpenAPI schema (`Review`:
  `verdict`, `scores`, `findings`, `unsupportedClaims`, `missingInformation`, `summary`), but the example
  responses show the no-AI answers (404 and 503).
- **`readByAi`, `found` and the rows** returned by uploads depend on the file, the built-in reader and,
  when configured, the AI. The example values are from the sample file.
- **The 409 and 429 answers** (idempotency conflict, rate limit) are documented from the code
  (`src/app/routers/api/middleware.py`, `src/app/core/limiter.py`) but were not exercised: rate limits are off in the test run.
