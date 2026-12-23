"""Organization ETL: the organization's MongoDB (read-only) → this project's MongoDB.

    extractor.py    read organization lab reports, read-only, in batches (src/app/integrations/org_db.py)
    transformer.py  clean, validate and normalise them (reuses the app's catalog, number and range parsing)
    loader.py       store them as patients / reports (EXTRACTED) / lab results in the project DB, idempotently
    pipeline.py     run Extract → Transform → Load with per-record errors and a run summary
    config.py       ORG_* settings and the field map

Separate from report generation and from app/services/etl (which builds `report_datasets` from the project's
own collections for the report pages). Run: `make org-etl` (dry run) / `make org-etl ARGS="--load"`.
See docs/specs/org-etl.md.
"""
