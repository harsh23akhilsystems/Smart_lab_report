---
name: mongodb-tracing
description: Use when changing the MongoDB copy (one collection, report_trace) or the latency traces - scripts/mongo_sync.py (make mongo-sync), app/services/latency_trace.py, app/services/timing.py (stage/note), trace fields (tenant_id, facility_id, model, status, latency_ms, error), or when adding timing to a new route or pipeline step. Keeps traces free of patient data and the app independent of MongoDB.
---

# MongoDB copy and latency traces

The app's data lives in `DATABASE_URL` (SQLite / PostgreSQL), always. MongoDB is only a **copy for viewing in
MongoDB Compass** plus **live latency traces**, all in **one collection, `report_trace`**: one document per report
(`_id` = report id) with patient basics, values, counts, AI token totals (`ai_tokens`, from the SQL `ai_usage` table), advice facts, a timeline and a `latency` list of every
traced request. Requests that never made a report go to the one document `_id = "requests-without-report"`.
The owner asked for exactly one collection: do not add other collections. The app must work exactly the same when MongoDB is down or
`MONGODB_URL` is empty.

| Piece | File | Writes |
|---|---|---|
| Settings | `app/config.py` (`mongodb_url`, `mongodb_db`, `tenant_id`, `facility_id`) | from `.env.local` |
| Step timer | `app/services/timing.py` (`stage()`, `note()`) | `perf.stage` log + the active trace |
| Request trace | `app/services/latency_trace.py` (`collect()`, `save_update()`) | pushes into `report_trace.<report>.latency` live (+ `slowest_request_s`), background thread |
| Report documents | `scripts/mongo_sync.py` (`make mongo-sync`) | `report_trace` fields except `latency` / `slowest_request_s`; drops old collections (`OLD_COLLECTIONS`) |

Traced requests: `quick_report`, `generate`, `regenerate_advice` (`app/routers/reports_api.py`), `pdf_export`
(`app/routers/pages.py`). Trace fields: `tenant_id`, `facility_id`, `kind`, `status` (success / fallback /
error), `model`, `latency_ms`, `error`, `stages`, `ms_by_stage`, `ai` (part latencies, cache hits, AI error types).

## Rules

1. **No patient data in traces.** Only stage names, durations, counts, model names, cache flags and error
   *types*. An error *message* is saved only for errors written for the user (`_USER_FACING` in
   `latency_trace.py`). Never put names, values, report text, prompts or AI output in `note()` / `stage()`.
2. **Never block or break a request.** Writes go through the single background `_writer`; failures are logged
   with the error type only. Do not add synchronous MongoDB calls to request code.
3. **`mongo_sync.py` never copies secrets:** `SKIP_COLUMNS` drops `users.password_hash` and
   `uploaded_files.storage_key`. A new secret column → add it there. Uploaded files are never copied.
4. **The sync is a mirror:** reports deleted in the app are deleted in MongoDB. It `$set`s every field except
   `latency` / `slowest_request_s` (owned by the live writer), so live entries are never lost or duplicated.
   It only touches the `MONGODB_DB` database (the local server may be shared with other projects).
5. **Tests never write to MongoDB:** `tests/conftest.py` sets `MONGODB_URL=""`; tests patch
   `latency_trace._writer.submit` to capture documents.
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
End-to-end without touching real data: set `MONGODB_DB=smart_lab_report_check` and a temporary
`DATABASE_URL`, run one `_quick_report_traced(...)`, read `report_trace`, then drop that database.

## Checklist

- [ ] No patient data, prompts or AI text in any trace field or log
- [ ] Request path unchanged when MongoDB is down (`MONGODB_URL=""`)
- [ ] Secrets excluded from the sync; only the `MONGODB_DB` database touched
- [ ] Tests updated and `make lint typecheck test` passes
