"""MongoDB data layer: plain model classes + a small unit-of-work session.

MongoDB (MONGODB_URL / MONGODB_DB) is the only database. Each model class is one collection; a document's
`_id` is the model's `id` (a random hex string, as before).

The session keeps the request's changes in memory and writes them on `commit()`:
- `add()` / `delete()` / changing attributes only change memory, so an error before `commit()` saves
  nothing (the same "all or nothing" a SQL transaction gave on the happy path; a crash *during* commit
  can leave part of it written, because a single MongoDB server has no multi-document transactions).
- Reads (`get`, `find`, relationship properties such as `report.results`) see the session's own unsaved
  changes, then MongoDB. Each document is loaded once per session (identity map), so two reads give the
  same Python object and a change made through one is seen through the other.
- `commit()` inserts new objects, replaces changed ones (compared with how they were loaded) and deletes
  removed ones. `rollback()` forgets every unsaved change.

Relationship lists keep insertion order (the `_seq` field), like the row order SQL gave before.
"""

import dataclasses
import enum
import itertools
import time
import types
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from typing import (
    Any,
    ClassVar,
    Self,
    TypeVar,
    Union,
    cast,
    dataclass_transform,
    get_args,
    get_origin,
    get_type_hints,
)

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

from app.core.connections.app_db import KindCollection, app_database, kind_collection

Doc = dict[str, Any]
M = TypeVar("M", bound="Base")


# ── Connection ────────────────────────────────────────────────────────────────────────────────────────
def mongo_database() -> Database[Doc]:
    """The app's MongoDB database (connection: src/app/core/connections/app_db.py)."""
    return app_database()


# ── Models ────────────────────────────────────────────────────────────────────────────────────────────
_seq_counter = itertools.count()


def _next_seq() -> int:
    """Increasing number for insertion order (time-based, so it keeps growing across restarts)."""
    return time.time_ns() // 1000 * 1000 + next(_seq_counter) % 1000


class Base:
    """A model class = one collection. Subclasses are `@model("collection")` dataclasses."""

    __collection__: ClassVar[str]
    registry: ClassVar[list[type["Base"]]] = []
    id: str

    # Set when the object is added to or loaded by a session (not stored).
    _db: "Session | None" = None
    _seq: int = 0

    def session(self) -> "Session":
        if self._db is None:
            raise RuntimeError(f"{type(self).__name__} is not attached to a session (db.add it first)")
        return self._db


@dataclass_transform(kw_only_default=True, eq_default=False, field_specifiers=(dataclasses.field,))
def model(collection: str) -> Callable[[type[M]], type[M]]:
    """Class decorator: keyword-only dataclass (identity equality, like ORM objects) + registration."""

    def wrap(cls: type[M]) -> type[M]:
        cls.__collection__ = collection
        dc = dataclasses.dataclass(kw_only=True, eq=False)(cls)
        Base.registry.append(dc)
        return dc

    return wrap


_KINDS: dict[type, dict[str, Any]] = {}


def _field_kinds(cls: type[Base]) -> dict[str, Any]:
    """field → enum class / `date` (needs converting to and from BSON), else None. Cached per class."""
    if cls in _KINDS:
        return _KINDS[cls]
    hints = get_type_hints(cls)
    kinds: dict[str, Any] = {}
    for f in dataclasses.fields(cls):  # type: ignore[arg-type]
        t = hints[f.name]
        args = get_args(t) if get_origin(t) in (Union, types.UnionType) else (t,)
        kind: Any = None
        for a in args:
            if isinstance(a, type) and issubclass(a, enum.Enum):
                kind = a
            elif a is date:
                kind = date
        kinds[f.name] = kind
    _KINDS[cls] = kinds
    return kinds


def to_doc(obj: Base) -> Doc:
    doc: Doc = {"_id": obj.id, "_seq": obj._seq}
    for name, kind in _field_kinds(type(obj)).items():
        if name == "id":
            continue
        v = getattr(obj, name)
        if v is not None and kind is date:
            v = v.isoformat()  # BSON has no date-only type
        elif isinstance(v, enum.Enum):
            v = v.value
        doc[name] = v
    return doc


def from_doc(cls: type[M], doc: Doc) -> M:
    values: dict[str, Any] = {}
    for name, kind in _field_kinds(cls).items():
        v = doc.get("_id") if name == "id" else doc.get(name)
        if v is not None and kind is date:
            v = date.fromisoformat(v) if isinstance(v, str) else v.date() if isinstance(v, datetime) else v
        elif v is not None and kind is not None:
            v = kind(v)
        if name in doc or name == "id":
            values[name] = v
    obj = cls(**values)
    obj._seq = int(doc.get("_seq") or 0)
    return obj


def collection(cls: type[Base]) -> "KindCollection":
    """The model's documents: one kind inside the single app collection
    (see src/app/core/connections/app_db.py)."""
    return kind_collection(cls.__collection__)


# ── Queries ───────────────────────────────────────────────────────────────────────────────────────────
def _mongo_filter(where: dict[str, Any]) -> Doc:
    flt: Doc = {}
    for key, v in where.items():
        field, _, op = key.partition("__")
        if field == "id":
            field = "_id"
        if op == "in":
            flt[field] = {"$in": [x.value if isinstance(x, enum.Enum) else x for x in v]}
        elif op == "gte":
            flt[field] = {"$gte": v}
        else:
            flt[field] = v.value if isinstance(v, enum.Enum) else v
    return flt


def _matches(obj: Base, where: dict[str, Any]) -> bool:
    for key, v in where.items():
        field, _, op = key.partition("__")
        have = getattr(obj, field)
        if op == "in":
            if have not in v:
                return False
        elif op == "gte":
            if have is None or have < v:
                return False
        elif have != v:
            return False
    return True


def _sort_key(order: str) -> tuple[str, int]:
    return (order[1:], DESCENDING) if order.startswith("-") else (order, ASCENDING)


# ── Session ───────────────────────────────────────────────────────────────────────────────────────────
class Session:
    """One per request (FastAPI dependency `get_db`) or `with SessionLocal() as db:` in scripts/tests."""

    def __init__(self) -> None:
        self._db = mongo_database()
        self._loaded: dict[tuple[type[Base], str], Base] = {}  # identity map
        self._snapshots: dict[tuple[type[Base], str], Doc] = {}  # as loaded / last committed
        self._new: dict[tuple[type[Base], str], Base] = {}
        self._deleted: dict[tuple[type[Base], str], Base] = {}

    # context manager -----------------------------------------------------------------------------
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.rollback()

    # identity ------------------------------------------------------------------------------------
    @staticmethod
    def _key(obj: Base) -> tuple[type[Base], str]:
        return (type(obj), obj.id)

    def _attach(self, cls: type[M], doc: Doc) -> M:
        key = (cls, str(doc["_id"]))
        existing = self._loaded.get(key)
        if existing is not None:
            return existing  # type: ignore[return-value]
        obj = from_doc(cls, doc)
        obj._db = self
        self._loaded[key] = obj
        self._snapshots[key] = to_doc(obj)
        return obj

    # writes (in memory until commit) ---------------------------------------------------------------
    def add(self, obj: Base) -> None:
        key = self._key(obj)
        if key in self._deleted:
            del self._deleted[key]
            return
        if key in self._loaded:
            return
        obj._db = self
        if not obj._seq:
            obj._seq = _next_seq()
        self._new[key] = obj
        self._loaded[key] = obj

    def add_all(self, objs: list[Base]) -> None:
        for obj in objs:
            self.add(obj)

    def delete(self, obj: Base) -> None:
        key = self._key(obj)
        if self._new.pop(key, None) is not None:
            self._loaded.pop(key, None)
            return
        self._deleted[key] = obj

    def flush(self) -> None:
        """Nothing to do: reads already see unsaved changes. Kept so call sites read like before."""

    def refresh(self, obj: Base) -> None:
        """Nothing to do: relationship properties are read fresh each time."""

    def commit(self) -> None:
        now_inserts = list(self._new.values())
        for obj in now_inserts:
            doc = to_doc(obj)
            collection(type(obj)).insert_one(doc)
            self._snapshots[self._key(obj)] = to_doc(obj)
        self._new.clear()
        for key, obj in list(self._loaded.items()):
            if key in self._deleted:
                continue
            doc = to_doc(obj)
            if doc != self._snapshots.get(key):
                before = self._snapshots.get(key, {})
                if "updated_at" in doc and doc["updated_at"] == before.get("updated_at"):
                    obj.updated_at = datetime.now(UTC)  # type: ignore[attr-defined]  # as SQL onupdate did
                    doc = to_doc(obj)
                collection(type(obj)).replace_one({"_id": obj.id}, doc, upsert=True)
                self._snapshots[key] = doc
        for key, obj in list(self._deleted.items()):
            collection(type(obj)).delete_one({"_id": obj.id})
            self._loaded.pop(key, None)
            self._snapshots.pop(key, None)
        self._deleted.clear()

    def rollback(self) -> None:
        """Forget unsaved changes; objects already handed out stay as they are but are detached."""
        for obj in self._loaded.values():
            obj._db = None
        self._loaded.clear()
        self._snapshots.clear()
        self._new.clear()
        self._deleted.clear()

    # reads ---------------------------------------------------------------------------------------
    def get(self, cls: type[M], id_: str) -> M | None:
        key = (cls, id_)
        if key in self._deleted:
            return None
        if key in self._loaded:
            return self._loaded[key]  # type: ignore[return-value]
        doc = collection(cls).find_one({"_id": id_})
        return self._attach(cls, doc) if doc is not None else None

    def find(
        self, cls: type[M], *, order: str | None = None, limit: int | None = None, **where: Any
    ) -> list[M]:
        """Objects of `cls` whose fields equal `where` (`field__in=[…]`, `field__gte=x` also work).

        `order` = a field name, "-field" for newest/highest first; default = insertion order.
        """
        cursor = collection(cls).find(_mongo_filter(where))
        field, direction = _sort_key(order) if order else ("_seq", ASCENDING)
        cursor = cursor.sort([(field, direction), ("_seq", direction)])
        if limit is not None:
            cursor = cursor.limit(limit + len(self._deleted) + len(self._loaded))
        found: dict[int, M] = {id(o): o for o in (self._attach(cls, d) for d in cursor)}
        for (kcls, _), obj in self._loaded.items():  # unsaved / changed objects of this session
            if kcls is cls:
                found.setdefault(id(obj), cast(M, obj))
        out = [o for o in found.values() if self._key(o) not in self._deleted and _matches(o, where)]
        out.sort(key=lambda o: o._seq, reverse=direction == DESCENDING)
        if order:
            out.sort(key=lambda o: _none_last(getattr(o, field), direction), reverse=direction == DESCENDING)
        return out[:limit] if limit is not None else out

    def first(self, cls: type[M], *, order: str | None = None, **where: Any) -> M | None:
        rows = self.find(cls, order=order, limit=1, **where)
        return rows[0] if rows else None

    def exists(self, cls: type[Base], **where: Any) -> bool:
        return self.first(cls, **where) is not None


def _none_last(v: Any, direction: int) -> tuple[bool, Any]:
    """Sort key that puts None at the end in both directions (as the SQL queries did for timestamps)."""
    missing = v is None
    return (not missing, v) if direction == DESCENDING else (missing, v)


SessionLocal = Session


def get_db() -> Iterator[Session]:
    db = Session()
    try:
        yield db
    finally:
        db.close()


def ensure_indexes() -> None:
    """Unique keys and the indexes the app's queries use (per kind). Safe to run on every start."""
    kc = kind_collection
    kc("users").create_index("email", unique=True)
    kc("patients").create_index("owner_user_id")
    kc("reports").create_index("public_ref", unique=True)
    kc("reports").create_index([("patient_id", ASCENDING), ("created_at", DESCENDING)])
    kc("reports").create_index([("status", ASCENDING), ("generated_at", ASCENDING)])
    kc("reports").create_index("created_at")
    for name in ("lab_results", "consultations", "ai_activity"):
        kc(name).create_index([("report_id", ASCENDING), ("_seq", ASCENDING)])
    kc("consultations").create_index("input_hash")
    kc("ai_usage").create_index("report_id")
    kc("ai_usage").create_index("created_at")
    kc("reports").create_index("hospital_id")
    kc("hospitals").create_index("slug", unique=True)
    for name in ("hospital_labs", "hospital_accreditations", "hospital_assets", "report_templates"):
        kc(name).create_index("hospital_id")
    kc("hospital_branding").create_index("hospital_id", unique=True)
