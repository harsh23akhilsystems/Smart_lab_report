"""Build the report PDF in a chosen printing format, a preview of it, and the signed download link.

The preview is exactly the PDF that will download: it is built once, kept in memory for a few minutes
(per user, report, format and language) and handed to the download that follows. Its page images are
served from /files/report-preview/<key>/<n>.png, where <key> is the cache key (a SHA-256, hex). Nothing is
written to disk. The cache only ever answers the user who built the PDF.
"""

import hashlib
import io
import json
import time
from collections import OrderedDict
from dataclasses import replace
from typing import Any

import pypdfium2 as pdfium

from app.core.db import Session
from app.models import Report
from app.services.hospitals.print_template import PrintTemplate, from_stored
from app.services.pdf.export import export_pdf
from app.services.report.generate import render_context

CACHE_TTL_S = 300
CACHE_MAX = 8
PREVIEW_PAGES = 4
PREVIEW_SCALE = 0.75  # ~54 dpi: readable thumbnails, small payload

_cache: OrderedDict[str, tuple[float, str, bytes]] = OrderedDict()  # key → (time, user id, pdf)
_images: dict[str, tuple[list[bytes], int]] = {}  # key → (first page images, page count)


def template_json(t: PrintTemplate) -> str:
    return json.dumps(t.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))


def template_from_json(raw: str | None) -> PrintTemplate | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return from_stored(data) if isinstance(data, dict) else None


def _key(user_id: str, report: Report, t: PrintTemplate, lang: str) -> str:
    state = "|".join(
        str(x)
        for x in (
            user_id,
            report.id,
            report.status,
            report.generated_at,
            report.approved_at,
            report.hospital_id,
            lang,
            template_json(t),
        )
    )
    return hashlib.sha256(state.encode()).hexdigest()


def _cached(key: str, user_id: str) -> bytes | None:
    hit = _cache.get(key)
    if hit is None:
        return None
    at, owner, pdf = hit
    if time.monotonic() - at > CACHE_TTL_S:
        _drop(key)
        return None
    return pdf if owner == user_id else None


def _drop(key: str) -> None:
    _cache.pop(key, None)
    _images.pop(key, None)


def _store(key: str, user_id: str, pdf: bytes) -> None:
    _cache[key] = (time.monotonic(), user_id, pdf)
    _cache.move_to_end(key)
    while len(_cache) > CACHE_MAX:
        _drop(next(iter(_cache)))


def clear_cache() -> None:
    _cache.clear()
    _images.clear()


async def build_pdf(db: Session, report: Report, user_id: str, lang: str, t: PrintTemplate) -> bytes:
    """The PDF as it downloads (the cover already says "Downloaded: yes"), built or from the cache."""
    return (await _build(db, report, user_id, lang, t))[1]


async def _build(db: Session, report: Report, user_id: str, lang: str, t: PrintTemplate) -> tuple[str, bytes]:
    key = _key(user_id, report, t, lang)
    pdf = _cached(key, user_id)
    if pdf is not None:
        return key, pdf

    def build(page_map: dict[str, int] | None) -> dict[str, Any]:
        ctx = render_context(db, report, lang=lang, mode="print", page_map=page_map, template=t)
        ctx["v"] = replace(ctx["v"], downloaded=True)
        return ctx

    pdf = await export_pdf(build)
    _store(key, user_id, pdf)
    return key, pdf


async def preview(
    db: Session, report: Report, user_id: str, lang: str, t: PrintTemplate
) -> tuple[str, int, int]:
    """Build (or reuse) the PDF and its first page images: (key, images, page count)."""
    key, pdf = await _build(db, report, user_id, lang, t)
    if key not in _images:
        _images[key] = render_pages(pdf)
    images, count = _images[key]
    return key, len(images), count


def preview_image(key: str, user_id: str, n: int) -> bytes | None:
    """Page n (1-based) of a preview this user built, while it is cached."""
    if _cached(key, user_id) is None:
        return None
    pages = _images.get(key, ([], 0))[0]
    return pages[n - 1] if 1 <= n <= len(pages) else None


def render_pages(pdf: bytes, pages: int = PREVIEW_PAGES) -> tuple[list[bytes], int]:
    """PNG images of the first pages, and the page count."""
    doc = pdfium.PdfDocument(pdf)
    try:
        out: list[bytes] = []
        for i in range(min(pages, len(doc))):
            img = doc[i].render(scale=PREVIEW_SCALE).to_pil()
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            out.append(buf.getvalue())
        return out, len(doc)
    finally:
        doc.close()
