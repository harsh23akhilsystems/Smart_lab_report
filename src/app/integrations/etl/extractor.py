"""Extract: read organization lab reports, read-only, in batches.

Every document is handed on as an immutable snapshot: a deep copy wrapped so the transformer cannot change it
by accident (the organization's data in memory stays exactly as read). The connection refuses to start
unless its user is read-only (src/app/integrations/org_db.py).

Grouping (`group_by`, default "order_id"): in the LIS one document is one service of an order, so all the
documents of one order are read together (one extra `find` by order ids per batch) and handed on as one
record. An order is handed on once per run, however its documents are spread over the batches.
"""

import copy
from collections.abc import Iterator
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from app.integrations.org_db import OrgReader, OrgSettings


@dataclass(frozen=True)
class SourceRecord:
    """One report's organization documents as read (read-only views) and its position in the run."""

    docs: tuple[MappingProxyType[str, Any], ...]
    batch: int
    key: str  # the group value (order id), or the document _id when not grouping

    @property
    def doc(self) -> MappingProxyType[str, Any]:
        return self.docs[0]

    @property
    def source_id(self) -> str:
        return self.key


def freeze(value: Any) -> Any:
    """Deep, read-only copy: dicts → MappingProxyType, lists → tuples."""
    if isinstance(value, dict):
        return MappingProxyType({k: freeze(v) for k, v in value.items()})
    if isinstance(value, list | tuple):
        return tuple(freeze(v) for v in value)
    return copy.deepcopy(value)


class Extractor:
    """Opens the read-only connection, verifies it, then yields `SourceRecord`s batch by batch."""

    def __init__(self, cfg: OrgSettings, reader: OrgReader | None = None, group_by: str = "") -> None:
        self._reader = reader or OrgReader(cfg)
        self._group_by = group_by
        self.updated_path = ""  # set to track the newest last-change time read (incremental sync)
        self.max_id: Any = None  # the newest _id / last-change time among the documents handed on
        self.max_updated: Any = None

    @property
    def audit(self) -> Any:
        return self._reader.audit

    @property
    def privileged(self) -> bool:
        return bool(getattr(self._reader, "privileged", False))

    def __enter__(self) -> "Extractor":
        self._reader.verify_read_only()  # stops here for admin / read-write / anonymous users
        return self

    def __exit__(self, *exc: object) -> None:
        self._reader.close()

    def count(self) -> int:
        return self._reader.count()

    def _seen(self, doc: Any) -> None:
        try:
            if self.max_id is None or doc.get("_id") > self.max_id:
                self.max_id = doc.get("_id")
        except TypeError:
            pass
        if self.updated_path:
            u = _get(doc, self.updated_path)
            try:
                if u is not None and (self.max_updated is None or u > self.max_updated):
                    self.max_updated = u
            except TypeError:
                pass

    def records(
        self, *, limit: int | None = None, where: dict[str, Any] | None = None
    ) -> Iterator[SourceRecord]:
        """Records in `_id` order; `limit` = at most this many records (reports); `where` = extra filter."""
        if not self._group_by:
            for n, batch in enumerate(self._reader.iter_batches(limit=limit, where=where), start=1):
                for doc in batch:
                    self._seen(doc)
                    yield SourceRecord(docs=(freeze(doc),), batch=n, key=str(doc.get("_id")))
            return
        path = self._group_by
        seen: set[str] = set()
        emitted = 0
        for n, batch in enumerate(self._reader.iter_batches(where=where), start=1):
            fresh: dict[str, Any] = {}
            for doc in batch:
                self._seen(doc)
                value = _get(doc, path)
                if value is None or value == "":
                    if limit is not None and emitted >= limit:
                        return
                    emitted += 1  # no group value: on its own (the transformer rejects it)
                    yield SourceRecord(docs=(freeze(doc),), batch=n, key=str(doc.get("_id")))
                elif str(value) not in seen and str(value) not in fresh:
                    fresh[str(value)] = value
            groups: dict[str, list[Any]] = {k: [] for k in fresh}
            for doc in self._reader.find_in(path, list(fresh.values())):
                self._seen(doc)
                k = str(_get(doc, path))
                if k in groups:
                    groups[k].append(doc)
            for k, docs in groups.items():
                if not docs:  # gone between the two reads
                    continue
                if limit is not None and emitted >= limit:
                    return
                seen.add(k)
                emitted += 1
                yield SourceRecord(docs=tuple(freeze(d) for d in docs), batch=n, key=k)


def _get(doc: Any, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(doc, dict):
            return None
        doc = doc.get(part)
    return doc
