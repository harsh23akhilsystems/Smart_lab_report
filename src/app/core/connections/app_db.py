"""WRITE side: the app's MongoDB (MONGODB_URL_Storing / MONGODB_DB_Storing in .env.local).

The app's database is `smart_lab_report`. Each kind of data is its own collection in it:
users, patients, reports, lab_results, consultations, ai_usage, report_trace.
Documents keep their plain ids (`_id` = the model's id), with no extra `kind` field.

`KindCollection(kind)` is the collection for one kind, with a pymongo-like surface, so callers
use the same calls as before. Unique indexes only apply to documents that have the unique field.
"""

from collections.abc import Iterator
from typing import Any

from pymongo import ASCENDING
from pymongo.collection import Collection
from pymongo.database import Database

from app.core.config import get_settings
from app.core.connections import Doc, mongo_client


def app_database() -> Database[Doc]:
    """The app's database (`smart_lab_report`)."""
    s = get_settings()
    return mongo_client(s.mongodb_url)[s.mongodb_db]


def kind_collection(kind: str) -> "KindCollection":
    return KindCollection(kind)


class KindDatabase:
    """`kind_database()["reports"]` returns the collection for that kind."""

    def __getitem__(self, kind: str) -> "KindCollection":
        return KindCollection(kind)


def kind_database() -> KindDatabase:
    return KindDatabase()


class KindCollection:
    """One collection of the app's database, with a pymongo-like surface."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.name = kind

    @property
    def _c(self) -> Collection[Doc]:
        return app_database()[self.kind]

    # reads ----------------------------------------------------------------------------------------
    def find_one(
        self,
        flt: dict[str, Any] | None = None,
        projection: Any = None,
        sort: list[tuple[str, int]] | None = None,
    ) -> Doc | None:
        return self._c.find_one(flt or {}, projection, sort=sort)

    def find(self, flt: dict[str, Any] | None = None, projection: Any = None) -> "_Cursor":
        return _Cursor(self._c, flt or {}, projection)

    def count_documents(self, flt: dict[str, Any] | None = None) -> int:
        return int(self._c.count_documents(flt or {}))

    def estimated_document_count(self) -> int:
        return self.count_documents({})

    def aggregate(self, pipeline: list[Doc]) -> Any:
        return self._c.aggregate(pipeline)

    # writes ---------------------------------------------------------------------------------------
    def insert_one(self, doc: Doc) -> Any:
        return self._c.insert_one(doc)

    def replace_one(self, flt: dict[str, Any], doc: Doc, upsert: bool = False) -> Any:
        return self._c.replace_one(flt, doc, upsert=upsert)

    def update_one(self, flt: dict[str, Any], update: Doc, upsert: bool = False) -> Any:
        return self._c.update_one(flt, update, upsert=upsert)

    def delete_one(self, flt: dict[str, Any]) -> Any:
        return self._c.delete_one(flt)

    def delete_many(self, flt: dict[str, Any]) -> Any:
        return self._c.delete_many(flt)

    # indexes --------------------------------------------------------------------------------------
    def create_index(self, keys: Any, unique: bool = False, **kwargs: Any) -> str:
        fields = [(keys, ASCENDING)] if isinstance(keys, str) else list(keys)
        if unique:
            # Only documents that have the unique field count (missing ≠ duplicate).
            kwargs.setdefault("partialFilterExpression", {f: {"$exists": True} for f, _ in fields})
        return str(self._c.create_index(fields, unique=unique, **kwargs))


class _Cursor:
    """A find() result: sort / limit / skip, then iteration yields documents."""

    def __init__(self, coll: Collection[Doc], flt: Doc, projection: Any) -> None:
        self._coll = coll
        self._flt = flt
        self._proj = projection
        self._sort: list[tuple[str, int]] | None = None
        self._limit: int | None = None
        self._skip: int | None = None

    def sort(self, key: Any, direction: int = ASCENDING) -> "_Cursor":
        self._sort = list(key) if isinstance(key, list) else [(key, direction)]
        return self

    def limit(self, n: int) -> "_Cursor":
        self._limit = n
        return self

    def skip(self, n: int) -> "_Cursor":
        self._skip = n
        return self

    def __iter__(self) -> Iterator[Doc]:
        cur = self._coll.find(self._flt, self._proj)
        if self._sort:
            cur = cur.sort(self._sort)
        if self._skip:
            cur = cur.skip(self._skip)
        if self._limit:
            cur = cur.limit(self._limit)
        yield from cur
