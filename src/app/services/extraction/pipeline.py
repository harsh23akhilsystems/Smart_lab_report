"""Upload bytes → candidate rows. Text layer first, OCR fallback per page. See extraction-pipeline.md."""

import io
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

import pdfplumber
import pypdfium2 as pdfium
import pytesseract
from PIL import Image, ImageFilter, ImageOps

from app.core.config import get_settings
from app.services.extraction.normalize import normalize_rows
from app.services.extraction.parser import (
    ParsedRow,
    find_previous_date,
    find_sample_date,
    has_number,
    parse_lines,
)

log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = 60_000_000  # decompression-bomb guard
MIN_TEXT_CHARS = 40
OCR_DPI = 300
OCR_TIMEOUT_S = 60
MAX_PAGES = 30

Kind = Literal["pdf", "jpeg", "png"]


class ExtractionError(Exception):
    """User-facing extraction problem (message is safe to show)."""


@dataclass
class ExtractedRow:
    row: ParsedRow
    code: str | None
    source: Literal["pdf_text", "ocr", "ai_structured"]


@dataclass
class ExtractionResult:
    rows: list[ExtractedRow] = field(default_factory=list)
    method: Literal["pdf_text", "ocr", "mixed"] = "pdf_text"
    sample_date: date | None = None
    previous_date: date | None = None  # date of a "Before"/"Previous" column, if printed
    pages: int = 0
    unparsed_lines: list[str] = field(default_factory=list)


def sniff_kind(data: bytes) -> Kind | None:
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    return None


def _prep(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img) or img
    img = ImageOps.grayscale(img)
    if img.width < 2000:
        scale = 2000 / img.width
        img = img.resize((2000, int(img.height * scale)), Image.Resampling.LANCZOS)
    img = ImageOps.autocontrast(img)
    return img.filter(ImageFilter.SHARPEN)


def ocr_lines(img: Image.Image) -> list[tuple[str, float]]:
    s = get_settings()
    config = "--psm 6"
    if s.tessdata_dir:
        config += f' --tessdata-dir "{s.tessdata_dir}"'
    try:
        data = pytesseract.image_to_data(
            _prep(img),
            lang="eng",
            config=config,
            output_type=pytesseract.Output.DICT,
            timeout=OCR_TIMEOUT_S,
        )
    except (pytesseract.TesseractNotFoundError, pytesseract.TesseractError) as e:
        log.error("ocr.unavailable", extra={"error": type(e).__name__})
        raise ExtractionError(
            "This file needs OCR (it is a scan or photo), but OCR is not set up on this server. "
            "Please upload a text PDF, or enter the values manually below."
        ) from e
    except RuntimeError as e:  # pytesseract timeout
        raise ExtractionError("Reading this scan took too long. Try a clearer or smaller image.") from e
    lines: dict[tuple[int, int, int], list[tuple[str, float]]] = {}
    for i, word in enumerate(data["text"]):
        if not str(word).strip():
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append((str(word), float(data["conf"][i])))
    out = []
    for key in sorted(lines):
        words = lines[key]
        confs = [c for _, c in words if c >= 0]
        out.append((" ".join(w for w, _ in words), sum(confs) / len(confs) if confs else 0.0))
    return out


def _pdf_lines(data: bytes) -> tuple[list[tuple[str, float | None, str]], int]:
    """Returns [(line, confidence, source)], page count."""
    out: list[tuple[str, float | None, str]] = []
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as e:  # encrypted or corrupt
        raise ExtractionError(
            "We couldn't open this PDF. If it is password-protected, please upload an unlocked copy."
        ) from e
    with pdf:
        n = len(pdf.pages)
        if n > MAX_PAGES:
            raise ExtractionError(f"This PDF has {n} pages; the limit is {MAX_PAGES}.")
        ocr_pages: list[int] = []
        for i, page in enumerate(pdf.pages):
            text = page.extract_text(x_tolerance=1.5) or ""
            if sum(not c.isspace() for c in text) < MIN_TEXT_CHARS:
                ocr_pages.append(i)
            else:
                out.extend((ln, None, "pdf_text") for ln in text.splitlines())
    if ocr_pages:
        doc = pdfium.PdfDocument(data)
        try:
            for i in ocr_pages:
                img = doc[i].render(scale=OCR_DPI / 72).to_pil()
                out.extend((ln, c, "ocr") for ln, c in ocr_lines(img))
        finally:
            doc.close()
    return out, n


def read_lines(data: bytes) -> tuple[list[tuple[str, float | None, str]], int]:
    """Raw text lines of a PDF/image: [(line, OCR confidence or None, source)], page count."""
    kind = sniff_kind(data)
    if kind is None:
        raise ExtractionError("Please upload a PDF, JPG or PNG file.")
    if kind == "pdf":
        return _pdf_lines(data)
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:
        raise ExtractionError("We couldn't read this image. Try a clearer photo.") from e
    return [(ln, c, "ocr") for ln, c in ocr_lines(img)], 1


def extract(data: bytes) -> ExtractionResult:
    lines, pages = read_lines(data)

    res = ExtractionResult(pages=pages)
    sources = {src for _, _, src in lines}
    res.method = "mixed" if len(sources) > 1 else ("ocr" if "ocr" in sources else "pdf_text")
    text = "\n".join(ln for ln, _, _ in lines)
    res.sample_date = find_sample_date(text)
    res.previous_date = find_previous_date(text)

    parsed: list[tuple[ParsedRow, str]] = []
    for i, row in parse_lines([(ln, conf) for ln, conf, _ in lines]):
        ln, _conf, src = lines[i]
        if row is not None:
            parsed.append((row, src))
        elif has_number(ln):
            res.unparsed_lines.append(ln)

    src_by_id = {id(r): s for r, s in parsed}
    for row, code in normalize_rows([r for r, _ in parsed]):
        src = src_by_id.get(id(row), "pdf_text")
        res.rows.append(ExtractedRow(row=row, code=code, source=src))  # type: ignore[arg-type]
    log.info("extraction.done", extra={"pages": pages, "rows": len(res.rows), "method": res.method})
    return res
