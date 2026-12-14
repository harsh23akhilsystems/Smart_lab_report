"""READ side, READ-ONLY: the organization's MongoDB (MONGODB_URL_ETL / MONGODB_DB_ETL in .env.local).

The organization database is never written to. Four layers make sure of it:

1. Credentials: a dedicated MongoDB user with only the built-in `read` role (see docs/specs/org-etl.md).
   `verify_read_only()` asks the server for the signed-in user's privileges (`connectionStatus`) and
   refuses to continue when there is no signed-in user, or any granted action is not a read action (admin,
   readWrite, dbOwner, root … are all refused). There is no switch to skip this check.
2. API: `OrgReader` exposes only `find` (paged, or by a list of keys), `count` and database / collection
   names. The pymongo client and collections stay private: no write, drop or index method is reachable.
3. Client options: `retryWrites=false`, `readPreference=secondaryPreferred` (a replica set serves reads from a
   secondary when there is one), and a distinct appName so the organization's DBA can see these connections.
4. Audit: every command sent on this client is recorded (`CommandAudit`); a command that is not a read is
   logged as an error and counted, and the ETL run summary reports `org_write_commands` (must be 0).

The connection URL holds the password: it is a SecretStr, never logged, never shown in errors.
"""

import logging
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.monitoring import CommandFailedEvent, CommandListener, CommandStartedEvent, CommandSucceededEvent

log = logging.getLogger("app.etl.org")
Doc = dict[str, Any]

# Privilege actions a read-only user may hold (MongoDB built-in `read` role and harmless session actions).
READ_ACTIONS = frozenset(
    {
        "find", "listCollections", "listIndexes", "listSearchIndexes", "collStats", "dbStats", "dbHash",
        "changeStream", "killCursors", "listDatabases", "planCacheRead", "indexStats",
    }
)  # fmt: skip
# Commands this client may send. Anything else is reported as a write / non-read command.
READ_COMMANDS = frozenset(
    {
        "find", "getMore", "aggregate", "count", "countDocuments", "distinct", "listCollections",
        "listIndexes", "listDatabases", "killCursors", "connectionStatus", "ping", "hello", "isMaster",
        "ismaster", "buildInfo", "endSessions", "saslStart", "saslContinue", "authenticate", "getnonce",
    }
)  # fmt: skip


def _reason(exc: Exception) -> str:
    """A safe one-line reason (never the URL or the server's full message)."""
    name = type(exc).__name__
    code = getattr(exc, "code", None)
    if code == 18:  # AuthenticationFailed
        return "authentication failed: check the user, password and authSource"
    if name in ("ServerSelectionTimeoutError", "AutoReconnect", "NetworkTimeout"):
        return "server not reachable from this machine"
    return name if code is None else f"{name}, code {code}"


class OrgAccessError(RuntimeError):
    """The organization database cannot be used safely (message never contains credentials)."""


@dataclass
class CommandAudit(CommandListener):
    """Counts every command sent to the organization server; non-read commands are flagged."""

    commands: dict[str, int] = field(default_factory=dict)
    non_read: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def started(self, event: CommandStartedEvent) -> None:
        name = event.command_name
        with self._lock:
            self.commands[name] = self.commands.get(name, 0) + 1
            if name not in READ_COMMANDS:
                self.non_read.append(name)
        if name not in READ_COMMANDS:
            log.error("non-read command on the organization database: %s", name)

    def succeeded(self, event: CommandSucceededEvent) -> None:
        pass

    def failed(self, event: CommandFailedEvent) -> None:
        pass

    @property
    def write_commands(self) -> int:
        return len(self.non_read)


def is_read_only(status: Doc) -> bool:
    info = status.get("authInfo", {})
    actions = {a for p in info.get("authenticatedUserPrivileges") or [] for a in p.get("actions", [])}
    return bool(actions) and not (actions - READ_ACTIONS)


def check_privileges(status: Doc, *, allow_privileged: bool = False) -> list[str]:
    """Role names; raises OrgAccessError unless `connectionStatus` shows a signed-in, read-only user.

    `allow_privileged` (ORG_ALLOW_PRIVILEGED_READ=true, the owner's explicit choice) accepts a signed-in user
    that is NOT read-only. Then only layers 2-4 keep the database unwritten: the server would not refuse a
    write. A signed-in user is required either way."""
    info = status.get("authInfo", {})
    users = info.get("authenticatedUsers") or []
    if not users:
        raise OrgAccessError(
            "The organization connection is not signed in. Use a dedicated MongoDB user with only the "
            "`read` role (ORG_MONGODB_URL). Unauthenticated access is refused."
        )
    roles = {r.get("role") for r in info.get("authenticatedUserRoles") or []}
    actions = {a for p in info.get("authenticatedUserPrivileges") or [] for a in p.get("actions", [])}
    not_read = sorted(actions - READ_ACTIONS)
    if (not_read or not actions) and allow_privileged:
        log.warning("organization user is not read-only; allowed by ORG_ALLOW_PRIVILEGED_READ (reads only)")
    elif not_read or not actions:
        raise OrgAccessError(
            "The organization user is not read-only (roles: "
            + ", ".join(sorted(r for r in roles if r))
            + "). Create a user with only the `read` role; admin or read-write users are refused."
        )
    return sorted(r for r in roles if r)


@dataclass(frozen=True)
class OrgSettings:
    url: str  # contains the password: never log it
    database: str
    collection: str
    batch_size: int = 500
    timeout_ms: int = 10000
    allow_privileged: bool = False  # ORG_ALLOW_PRIVILEGED_READ: accept a user that is not read-only
    # Only documents matching every (field, value) pair are read; a tuple value means "any of these".
    match: tuple[tuple[str, str | tuple[str, ...]], ...] = ()

    def query(self) -> Doc:
        return {f: ({"$in": list(v)} if isinstance(v, tuple) else v) for f, v in self.match}


class OrgReader:
    """Read-only access to one organization collection. Use as a context manager."""

    def __init__(self, cfg: OrgSettings) -> None:
        self.audit = CommandAudit()
        self.privileged = False  # True once verified: the signed-in user is not read-only (allowed by opt-in)
        self._cfg = cfg
        try:
            self._client: MongoClient[Doc] = MongoClient(
                cfg.url,
                tz_aware=True,
                retryWrites=False,
                readPreference="secondaryPreferred",
                appname="smart-lab-report-etl-readonly",
                serverSelectionTimeoutMS=cfg.timeout_ms,
                event_listeners=[self.audit],
            )
        except Exception as exc:  # malformed URL etc.; the URL itself is never echoed
            raise OrgAccessError(f"Cannot open the organization connection ({type(exc).__name__}).") from None
        self._db = self._client[cfg.database]
        self._coll = self._db[cfg.collection]

    def __enter__(self) -> "OrgReader":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def verify_read_only(self) -> list[str]:
        """Refuse unless the signed-in user can only read (see module docstring). Returns its roles."""
        try:
            status = self._db.command({"connectionStatus": 1, "showPrivileges": True})
        except Exception as exc:
            raise OrgAccessError(f"Cannot reach the organization database ({_reason(exc)}).") from None
        roles = check_privileges(status, allow_privileged=self._cfg.allow_privileged)
        self.privileged = not is_read_only(status)
        return roles

    def database_names(self) -> list[str]:
        """Databases this user may read (names only)."""
        res = self._client.admin.command({"listDatabases": 1, "nameOnly": True, "authorizedDatabases": True})
        return sorted(d["name"] for d in res.get("databases", []))

    def collection_names(self) -> list[str]:
        """Collections in the configured database (names only)."""
        return sorted(self._db.list_collection_names())

    def count(self) -> int:
        return int(self._coll.count_documents(self._cfg.query()))

    def find_page(self, where: Doc, *, skip: int, limit: int, fields: list[str] | None = None) -> list[Doc]:
        """One page of matching documents, newest first (for the LIS browser page)."""
        query = {**self._cfg.query(), **where}
        projection = dict.fromkeys(fields, 1) if fields else None
        cursor = self._coll.find(query, projection).sort("_id", DESCENDING).skip(max(0, skip))
        return list(cursor.limit(max(1, min(limit, 200))))

    def find_in(self, field_path: str, values: list[Any]) -> list[Doc]:
        """Every matching document whose `field_path` is one of `values` (e.g. all results of some orders)."""
        if not values:
            return []
        query = {**self._cfg.query(), field_path: {"$in": values}}
        return list(self._coll.find(query).sort("_id", ASCENDING))

    def iter_batches(
        self, *, limit: int | None = None, after_id: Any = None, where: Doc | None = None
    ) -> Iterator[list[Doc]]:
        """All documents in `_id` order, in batches (keyset paging: flat memory on large collections)."""
        size = self._cfg.batch_size
        seen = 0
        last = after_id
        while limit is None or seen < limit:
            take = size if limit is None else min(size, limit - seen)
            query: Doc = {**self._cfg.query(), **(where or {})}
            if last is not None:
                query = {"$and": [query, {"_id": {"$gt": last}}]}
            batch = list(self._coll.find(query).sort("_id", ASCENDING).limit(take))
            if not batch:
                return
            seen += len(batch)
            last = batch[-1]["_id"]
            yield batch
