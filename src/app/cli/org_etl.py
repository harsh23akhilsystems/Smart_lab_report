"""Run the organization ETL from the command line (never from the web app).

uv run python -m app.cli.org_etl            dry run: read + transform, nothing imported
uv run python -m app.cli.org_etl --load     import into the project database
uv run python -m app.cli.org_etl --load --limit 50
uv run python -m app.cli.org_etl --sync     import only documents new / changed since the last load
uv run python -m app.cli.org_etl --check    connection check only: signs in, verifies the user is read-only,
                                            lists database / collection names (reads no documents)
"""

import argparse
import sys

from app.core.logging_setup import setup_logging
from app.integrations.etl.config import DB_NAME, EtlConfig, get_etl_config
from app.integrations.etl.pipeline import run
from app.integrations.org_db import OrgAccessError, OrgReader, OrgSettings


def check(cfg: EtlConfig) -> int:
    """Connection check: sign-in, connectionStatus, then (read-only user only) listDatabases and
    listCollections. Never reads a document."""
    if not cfg.has_url():
        print(cfg.problem())
        return 1
    assert cfg.mongodb_url is not None
    db = cfg.mongodb_db if cfg.mongodb_db and DB_NAME.match(cfg.mongodb_db) else None
    settings = OrgSettings(url=cfg.mongodb_url.get_secret_value(), database=db or "admin", collection="-")
    reader = OrgReader(settings)
    try:
        roles = reader.verify_read_only()
        if reader.privileged:
            print(
                f"signed in: OK, but NOT read-only (roles: {', '.join(roles)}); "
                "allowed by ORG_ALLOW_PRIVILEGED_READ"
            )
        else:
            print(f"signed in, read-only: OK (roles: {', '.join(roles)})")
        print("databases this user can read: " + (", ".join(reader.database_names()) or "(none)"))
        if db is None:
            print(cfg.problem())
        else:
            names = reader.collection_names()
            print(f"collections in {db}: " + (", ".join(names) or "(none)"))
            if cfg.reports_collection not in names:
                print(f"ORG_REPORTS_COLLECTION={cfg.reports_collection} is not one of them: set it")
    except OrgAccessError as e:
        print(f"REFUSED: {e}")
        return 1
    finally:
        reader.close()
        print(f"commands sent: {dict(reader.audit.commands)}  write commands: {reader.audit.write_commands}")
    return 0 if db and reader.audit.write_commands == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Organization MongoDB (read-only) → project MongoDB")
    ap.add_argument("--load", action="store_true", help="import (without it: dry run, nothing imported)")
    ap.add_argument("--limit", type=int, default=None, help="read at most this many organization reports")
    ap.add_argument("--check", action="store_true", help="connection check only (reads no documents)")
    ap.add_argument("--sync", action="store_true", help="import only new / changed documents (like the app)")
    args = ap.parse_args(argv)
    setup_logging()
    if args.check:
        return check(get_etl_config())
    load = args.load or args.sync
    summary = run(get_etl_config(), load=load, limit=args.limit, incremental=args.sync)
    print("\n".join(summary.lines()))
    return 0 if summary.status in ("ok", "partial") else 1


if __name__ == "__main__":
    sys.exit(main())
