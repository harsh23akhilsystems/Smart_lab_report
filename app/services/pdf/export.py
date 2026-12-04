"""A4 PDF export with Playwright (headless Chromium). See report-template.md "Page numbering".

Pipeline:
  1. cover + back cover → separate full-bleed one-page PDFs
  2. body (sections 2–17) → pass 1 PDF; read the hidden [[Snn]] markers to find each section's page
  3. body pass 2 with real page numbers in the table of contents
  4. header/footer overlay ("Page X of Y") rendered as its own PDF and stamped onto body pages
  5. merge: cover + stamped body + back cover

HTML is passed with set_content (CSS inlined), so no network/auth round-trip to our own server.

Performance: a single Playwright browser is launched once and shared across all page renders.
Cover, back cover and body pass 1 are rendered concurrently.
"""

import asyncio
import io
import re
from functools import lru_cache
from typing import Any

from markupsafe import Markup
from playwright.async_api import Browser, async_playwright
from pypdf import PdfReader, PdfWriter

from app.config import BASE_DIR
from app.services.report.sections import BODY_SECTIONS
from app.web import templates

CSS_PATH = BASE_DIR / "app" / "static" / "css" / "app.css"
BODY_MARGIN = {"top": "22mm", "bottom": "18mm", "left": "0mm", "right": "0mm"}
COVER_MARGIN = {"top": "0", "bottom": "0", "left": "0", "right": "0"}
_MARKER = re.compile(r"\[\[(?:S(\d{2})|B:([A-Z0-9_]+)|G:([a-z_]+))\]\]")


@lru_cache(maxsize=1)
def inline_css() -> Markup:
    """Our own compiled stylesheet (trusted, not user input) for inlining into print HTML."""
    return Markup(CSS_PATH.read_text(encoding="utf-8"))  # noqa: S704


def _render(template: str, ctx: dict[str, Any]) -> str:
    return templates.get_template(template).render({**ctx, "inline_css": inline_css()})


NO_MARGIN: dict[str, str] = {"top": "0", "bottom": "0", "left": "0", "right": "0"}


async def _render_pdf(
    browser: Browser,
    html: str,
    *,
    margin: dict[str, str] | None,
    background: bool,
) -> bytes:
    """Render one PDF page using a shared browser (no per-call launch)."""
    page = await browser.new_page()
    try:
        await page.set_viewport_size({"width": 1684, "height": 2384})  # A4 at ~150 dpi
        await page.emulate_media(media="print")
        await page.set_content(html, wait_until="networkidle", timeout=30000)
        await page.evaluate("document.fonts.ready")
        return await page.pdf(
            format="A4",
            print_background=background,
            margin=margin or NO_MARGIN,  # type: ignore[arg-type]
            prefer_css_page_size=False,
        )
    finally:
        await page.close()


def section_pages(pdf: bytes) -> dict[str, int]:
    """1-based page index inside the body PDF for each hidden marker.

    Keys: section key (from [[Snn]]), "b:CODE" for a finding card, "g:group" for a results panel.
    """
    by_num = {s.fileno: s.key for s in BODY_SECTIONS}  # markers carry the template file number
    found: dict[str, int] = {}
    for i, page in enumerate(PdfReader(io.BytesIO(pdf)).pages, start=1):
        text = (page.extract_text() or "").replace("\n", "")
        for m in _MARKER.finditer(text):
            if m.group(1):
                key = by_num.get(int(m.group(1)))
            elif m.group(2):
                key = f"b:{m.group(2)}"
            else:
                key = f"g:{m.group(3)}"
            if key and key not in found:
                found[key] = i
    return found


async def export_pdf(build_ctx: Any) -> bytes:
    """build_ctx(page_map: dict | None) -> template context (from report.generate.render_context).

    Launches one Chromium browser, reuses it for every render, and runs
    independent renders (cover / back cover / body pass 1) concurrently.
    """
    ctx0 = build_ctx(None)
    cover_html = _render("report/print_cover.html", {**ctx0, "which": "cover"})
    back_html = _render("report/print_cover.html", {**ctx0, "which": "back"})
    body1_html = _render("report/print_body.html", ctx0)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            # Phase 1: cover, back cover and body pass 1 — all independent, run concurrently.
            cover, back, body1 = await asyncio.gather(
                _render_pdf(browser, cover_html, margin=None, background=True),
                _render_pdf(browser, back_html, margin=None, background=True),
                _render_pdf(browser, body1_html, margin=BODY_MARGIN, background=True),
            )

            # Page map from body pass 1 → absolute page = cover (1) + body page.
            page_map = {k: v + 1 for k, v in section_pages(body1).items()}
            ctx = build_ctx(page_map)
            body2_html = _render("report/print_body.html", ctx)

            # Phase 2: body pass 2 depends on page_map from pass 1.
            body = await _render_pdf(browser, body2_html, margin=BODY_MARGIN, background=True)
            n_body = len(PdfReader(io.BytesIO(body)).pages)
            if n_body != len(PdfReader(io.BytesIO(body1)).pages):
                page_map = {k: v + 1 for k, v in section_pages(body).items()}
                ctx = build_ctx(page_map)
                body2_html = _render("report/print_body.html", ctx)
                body = await _render_pdf(browser, body2_html, margin=BODY_MARGIN, background=True)
                n_body = len(PdfReader(io.BytesIO(body)).pages)

            # Phase 3: overlay depends on final body page count.
            total = n_body + 2
            overlay = await _render_pdf(
                browser,
                _render(
                    "report/print_overlay.html",
                    {**ctx, "pages": list(range(2, total)), "total": total},
                ),
                margin=None,
                background=False,
            )
        finally:
            await browser.close()

    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(cover)))
    ov_pages = PdfReader(io.BytesIO(overlay)).pages
    for i, bp in enumerate(PdfReader(io.BytesIO(body)).pages):
        wp = writer.add_page(bp)
        if i < len(ov_pages):
            wp.merge_page(ov_pages[i])
    writer.append(PdfReader(io.BytesIO(back)))
    writer.add_metadata(
        {"/Title": f"Smart Lab Report {ctx0['v'].public_ref}", "/Author": "Augastam Lab Report"}
    )
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
