"""Read a PDF's text page by page: text layer first, OCR fallback, cached per PDF.

For each page:
    pdfplumber text layer has >= MIN_TEXT_CHARS non-whitespace chars → method "text_layer"
    otherwise → render with pypdfium2 at OCR_DPI, run Tesseract     → method "ocr"

The result for the whole PDF (every page, both methods) is cached as JSON in
data/cache/pdf_text/<sha256 of the PDF>.json. That file is exactly the text the
model was given, so Phase 4 can check evidence quotes against it.

Usage:
    pdf = read_pdf(Path("data/raw/x.pdf"))
    pdf.to_marked_text()   # "=== Page 1 ===\n..." string for the prompt
"""

import hashlib
import json
import logging
import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import pdfplumber
import pypdfium2
import pytesseract

from trade_compliance_agent.config import REPO_ROOT

log = logging.getLogger(__name__)

MIN_TEXT_CHARS = 25   # below this many non-whitespace chars, a page counts as "no text"
OCR_DPI = 300
OCR_LANG = "eng"
CACHE_DIR = REPO_ROOT / "data" / "cache" / "pdf_text"

Method = Literal["text_layer", "ocr"]


class PdfReadError(RuntimeError):
    """Raised when a PDF can't be turned into text."""


@dataclass(frozen=True)
class PageText:
    page: int                # 1-based, matches the "=== Page N ===" marker
    method: Method
    text: str
    text_layer_chars: int    # non-whitespace chars pdfplumber found (kept even if OCR was used)


@dataclass(frozen=True)
class PdfText:
    sha256: str
    pages: list[PageText]

    def to_marked_text(self) -> str:
        """The text exactly as the model sees it, with a marker before each page."""
        return "\n\n".join(f"=== Page {p.page} ===\n{p.text}" for p in self.pages)

    def count(self, method: Method) -> int:
        return sum(1 for p in self.pages if p.method == method)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cache_path_for(pdf_path: Path) -> Path:
    """Where the cached page text for this PDF lives (for Phase 4 evidence checks)."""
    return CACHE_DIR / f"{file_sha256(pdf_path)}.json"


def _count_chars(text: str) -> int:
    return len("".join(text.split()))


def _require_tesseract() -> str:
    """Return the Tesseract version, or fail clearly if it isn't installed."""
    try:
        return str(pytesseract.get_tesseract_version())
    except pytesseract.TesseractNotFoundError:
        raise PdfReadError(
            "Tesseract not found on PATH; it is needed to OCR pages without a text layer. "
            r"Install it and add C:\Program Files\Tesseract-OCR to PATH (see README, Setup section)."
        ) from None


def _ocr_page(doc: pypdfium2.PdfDocument, index: int) -> str:
    image = doc[index].render(scale=OCR_DPI / 72).to_pil()
    return pytesseract.image_to_string(image, lang=OCR_LANG)


def _log_page(pdf_name: str, p: PageText, cached: bool) -> None:
    suffix = " (cached)" if cached else ""
    if p.method == "ocr":
        log.warning(
            "Page %d of %s: %d text-layer chars -> OCR%s (evidence may contain OCR errors)",
            p.page, pdf_name, p.text_layer_chars, suffix,
        )
    else:
        log.info("Page %d of %s: %d text-layer chars -> text_layer%s", p.page, pdf_name, p.text_layer_chars, suffix)


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _load_cache(path: Path, sha256: str) -> PdfText | None:
    """Return the cached text, or None if missing, unreadable or made with other OCR settings."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if (data["sha256"], data["ocr_dpi"], data["ocr_lang"]) != (sha256, OCR_DPI, OCR_LANG):
            return None
        pages = [PageText(**p) for p in data["pages"]]
    except (OSError, ValueError, KeyError, TypeError) as err:
        log.warning("Ignoring unreadable cache file %s (%s)", path.name, err)
        return None
    return PdfText(sha256=sha256, pages=pages)


def _write_cache(path: Path, pdf_text: PdfText, file_name: str, tesseract_version: str | None) -> None:
    payload = {
        "sha256": pdf_text.sha256,
        "file_name": file_name,
        "ocr_dpi": OCR_DPI,
        "ocr_lang": OCR_LANG,
        "tesseract_version": tesseract_version,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "pages": [asdict(p) for p in pdf_text.pages],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write to a temp file, then rename: a crash never leaves half a JSON behind.
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def read_pdf(pdf_path: Path) -> PdfText:
    """Return the text of every page, using the cache when possible."""
    if not pdf_path.is_file():
        raise PdfReadError(f"File not found: {pdf_path}")

    sha256 = file_sha256(pdf_path)
    cache_file = CACHE_DIR / f"{sha256}.json"

    cached = _load_cache(cache_file, sha256)
    if cached is not None:
        log.info(
            "Using cached page text for %s (%d page(s): %d text_layer, %d ocr)",
            pdf_path.name, len(cached.pages), cached.count("text_layer"), cached.count("ocr"),
        )
        for p in cached.pages:
            _log_page(pdf_path.name, p, cached=True)
        return cached

    pages: list[PageText] = []
    tesseract_version: str | None = None
    pdfium_doc: pypdfium2.PdfDocument | None = None   # opened only if a page needs OCR
    ocr_seconds = 0.0
    try:
        with pdfplumber.open(pdf_path) as plumber_pdf:
            for page_no, plumber_page in enumerate(plumber_pdf.pages, start=1):
                text = plumber_page.extract_text() or ""
                n_chars = _count_chars(text)

                if n_chars >= MIN_TEXT_CHARS:
                    page = PageText(page_no, "text_layer", text, n_chars)
                else:
                    if tesseract_version is None:
                        tesseract_version = _require_tesseract()
                    if pdfium_doc is None:
                        pdfium_doc = pypdfium2.PdfDocument(pdf_path)
                    start = time.perf_counter()
                    page = PageText(page_no, "ocr", _ocr_page(pdfium_doc, page_no - 1), n_chars)
                    ocr_seconds += time.perf_counter() - start

                _log_page(pdf_path.name, page, cached=False)
                pages.append(page)
    finally:
        if pdfium_doc is not None:
            pdfium_doc.close()

    if all(_count_chars(p.text) == 0 for p in pages):
        raise PdfReadError(f"No text found in {pdf_path.name}, even after OCR")

    result = PdfText(sha256=sha256, pages=pages)
    log.info(
        "Read %s: %d page(s), %d text_layer, %d ocr (OCR took %.1fs)",
        pdf_path.name, len(pages), result.count("text_layer"), result.count("ocr"), ocr_seconds,
    )
    _write_cache(cache_file, result, pdf_path.name, tesseract_version)
    return result
