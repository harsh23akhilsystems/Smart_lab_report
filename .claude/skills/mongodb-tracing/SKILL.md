---
name: mongodb-tracing
description: Use when changing MongoDB storage (src/app/core/db.py, the smart_lab_report collection, kinds), the report_trace view or the latency traces - scripts/mongo_sync.py (make mongo-sync), src/app/services/latency_trace.py, src/app/services/timing.py (stage/note), trace fields (tenant_id, facility_id, model, status, latency_ms, error), or when adding timing to a new route or pipeline step. Keeps traces free of patient data and the report_trace view from ever touching the app collections.
---

# MongoDB data, report_trace view and latency traces

MongoDB is the app's **only database** (`src/app/core/db.py`): the database **`smart_lab_report`**, with one collection per kind
(users, patients, reports, lab_results, consultations, ai_usage, report_trace). Uploaded files are never stored
(only the values read from them). On top of that, **`report_trace`** is the readable view for MongoDB Compass:
one document per report (`_id` = report id) with patient basics, values, counts, AI token totals (`ai_tokens`,
from `ai_usage`), advice facts, a timeline and a `latency` list of every traced request. Requests that never made
a report go to the one document `_id = "requests-without-report"`. There are no other derived kinds (the report
ETL, prescriptions, audit log and file kinds were removed, see `docs/specs/data-model.md`). Do not add view kinds.
Data changes go through the session (`src/app/core/db.py`), never raw writes from request code.

| Piece | File | Writes |
|---|---|---|
| Settings | `src/app/core/config.py` (`mongodb_url`, `mongodb_db`, `latency_trace`, `tenant_id`, `facility_id`) | from `.env.local` |
| Connections | `src/app/core/connections/app_db.py` (the database, one collection per kind) | one shared MongoClient per URL |
| Step timer | `src/app/services/timing.py` (`stage()`, `note()`) | `perf.stage` log + the active trace |
| Request trace | `src/app/services/latency_trace.py` (`collect()`, `save_update()`) | pushes into `report_trace.<report>.latency` live (+ `slowest_request_s`), background thread |
| Report view | `scripts/mongo_sync.py` (`make mongo-sync`) | rebuilds `report_trace` from the app collections (all fields except `latency` / `slowest_request_s`); reads every other collection, never changes it |

Traced requests: `quick_report`, `generate`, `regenerate_advice` (`src/app/routers/api/v1/reports.py`), `pdf_export`
(`src/app/routers/pages/reports.py`). Trace fields: `tenant_id`, `facility_id`, `kind`, `status` (success / fallback /
error), `model`, `latency_ms`, `error`, `stages`, `ms_by_stage`, `ai` (part latencies, cache hits, AI error types).

## Rules

1. **No patient data in traces.** Only stage names, durations, counts, model names, cache flags and error
   *types*. An error *message* is saved only for errors written for the user (`_USER_FACING` in
   `latency_trace.py`). Never put names, values, report text, prompts or AI output in `note()` / `stage()`.
2. **Traces never block or break a request.** Trace writes go through the single background `_writer`; failures
   are logged with the error type only. Do not add synchronous trace writes to request code.
3. **`report_trace` never holds secrets:** `SKIP_FIELDS` in `mongo_sync.py` drops `password_hash`. A new secret
   field → add it there. Uploaded file bytes are never stored anywhere.
4. **The sync only writes `report_trace`:** reports deleted in the app are removed from it. It `$set`s every field
   except `latency` / `slowest_request_s` (owned by the live writer), so live entries are never lost or
   duplicated. It must never drop or change the app collections. Only the `MONGODB_DB` database is touched.
5. **Tests use a throwaway database:** `tests/conftest.py` sets `MONGODB_DB=slr_test_<random>` (dropped at the
   end) and `LATENCY_TRACE=false`; tests patch `latency_trace._writer.submit` to capture trace documents.
6. **Threads:** a trace is held in a `ContextVar`. Code inside `ThreadPoolExecutor` workers does not see it;
   record from the calling thread (as `_ai_advice` does with `parts_ms`).

## Steps

- **Time a new step:** wrap it in `with stage("area.step", count=n):`. It appears in every trace that contains it.
- **Trace a new route:** `with collect("kind") as trace: trace.set_report(report); ...`. For work run via
  `run_in_threadpool`, open `collect()` inside the worker function (see `_quick_report_traced`).
- **Add a trace field:** add it in `LatencyTrace.doc()` (it then appears in each `latency` entry), add an index
  (`latency.<field>`) in `mongo_sync.main()` if it is a common Compass filter, extend
  `tests/unit/test_latency_trace.py`, update `docs/specs/ai-consultation.md` (Timing logs) if AI-related.
- **Show more report data:** add the field to the document in `mongo_sync.build_traces` (never a new
  collection); check it is not a secret.

## Verify

```bash
uv run pytest tests/unit/test_latency_trace.py -q
make mongo-sync                       # prints document counts per collection
```
End-to-end without touching real data: set `MONGODB_DB=slr_check` and `LATENCY_TRACE=true`, run one
`_quick_report_traced(...)`, read `report_trace`, then drop that database.

## Checklist

- [ ] No patient data, prompts or AI text in any trace field or log
- [ ] Trace writes stay on the background writer (a slow MongoDB never delays the user through tracing)
- [ ] Secrets excluded from `report_trace`; app collections never dropped; only `MONGODB_DB` touched
- [ ] Tests updated and `make lint typecheck test` passes
