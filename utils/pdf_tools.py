"""
Everything about PDFs: download them, then get their text.

Strategy:
  1. Most call-for-proposals PDFs are "digital" PDFs: the text is already inside,
     pdfplumber reads it directly (fast and exact).
  2. Only if a PDF has almost no text (= it is a scanned image), we try OCR.
     OCR is optional: it needs Tesseract and Poppler installed on the computer.
     Without OCR, such a PDF is flagged "needs_ocr" in the pdf_methods column.

Long PDFs (some ANR documents have 150+ pages, 4-5 MB):
  - the download is streamed and stopped above config.MAX_PDF_MB,
  - we read at most config.MAX_PDF_PAGES pages and config.MAX_TEXT_CHARS characters,
    page by page, freeing the memory of each page (page.flush_cache()),
  - OCR reads only the first config.OCR_MAX_PAGES pages (it is slow).
The main call text is read first: annexes, templates, rules and FAQ come after (main_pdf_first).
"""
import os
import hashlib
import logging

import pdfplumber

import config
from utils import http_client

log = logging.getLogger(__name__)

# Words in a file name that usually mean "not the call text itself"
NOT_MAIN_WORDS = ["annexe", "trame", "template", "reglement", "règlement", "faq", "cv", "budget",
                  "formulaire", "modele", "modèle", "lettre"]


def main_pdf_first(urls):
    """Sort PDF links so that the main call text comes first and annexes / forms after."""
    main = []
    others = []
    for url in urls:
        name = url.split("/")[-1].split("?")[0].lower()
        if any(word in name for word in NOT_MAIN_WORDS):
            others.append(url)
        else:
            main.append(url)
    return main + others


def pdf_file_name(url):
    """Build a short and unique file name from a PDF URL (hash + end of the original name)."""
    short_hash = hashlib.md5(url.encode("utf-8")).hexdigest()[:10]
    original_name = url.split("/")[-1].split("?")[0]
    if not original_name.lower().endswith(".pdf"):
        original_name = original_name + ".pdf"
    return short_hash + "_" + original_name[-60:]


def download_pdf(url, source_name):
    """Download a PDF into data/pdfs/<source>/ and return its local path (None if it failed).
    Raises http_client.Blocked if the site refuses us."""
    folder = os.path.join(config.PDF_DIR, source_name)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, pdf_file_name(url))

    if os.path.exists(path):
        return path  # already downloaded during a previous run

    response = http_client.get(url, stream=True)
    if response is None:
        return None

    limit = config.MAX_PDF_MB * 1024 * 1024
    if int(response.headers.get("Content-Length") or 0) > limit:
        response.close()
        log.warning("PDF bigger than %s MB, skipped: %s", config.MAX_PDF_MB, url)
        return None

    # Write to a temporary file, chunk by chunk, and stop if the file gets too big
    temporary_path = path + ".part"
    size = 0
    first_bytes = b""
    with open(temporary_path, "wb") as file:
        for chunk in response.iter_content(64 * 1024):
            if not first_bytes:
                first_bytes = chunk[:4]
            size += len(chunk)
            if size > limit:
                break
            file.write(chunk)
    response.close()

    if size > limit:
        os.remove(temporary_path)
        log.warning("PDF bigger than %s MB, skipped: %s", config.MAX_PDF_MB, url)
        return None
    # Some "PDF" links actually lead to an HTML page: check the file really is a PDF
    if not first_bytes.startswith(b"%PDF"):
        os.remove(temporary_path)
        log.warning("Not a real PDF, skipped: %s", url)
        return None
    os.replace(temporary_path, path)
    return path


def extract_text_with_pdfplumber(path, max_pages=None, max_chars=None):
    """Read the text layer of a PDF page by page, within the page and character limits.
    Returns (text, number_of_pages_read, total_number_of_pages)."""
    if max_pages is None:
        max_pages = config.MAX_PDF_PAGES
    if max_chars is None:
        max_chars = config.MAX_TEXT_CHARS
    pages_text = []
    size = 0
    with pdfplumber.open(path) as pdf:
        total_pages = len(pdf.pages)
        for page in pdf.pages[:max_pages]:
            text = page.extract_text() or ""
            page.flush_cache()   # free the memory of this page (long documents)
            pages_text.append(text)
            size += len(text)
            if size >= max_chars:
                break
    if len(pages_text) < total_pages:
        log.info("Long PDF %s: %d of %d pages read", os.path.basename(path), len(pages_text), total_pages)
    return "\n\n".join(pages_text)[:max_chars], len(pages_text), total_pages


def extract_text_with_ocr(path):
    """Read a scanned PDF with OCR (Tesseract). Returns '' if the OCR tools are not installed."""
    try:
        import pytesseract
        from pdf2image import convert_from_path
    except ImportError:
        log.info("OCR libraries not installed, OCR skipped for %s", path)
        return ""

    try:
        images = convert_from_path(path, dpi=200, last_page=config.OCR_MAX_PAGES)
    except Exception as error:
        log.warning("Could not turn the PDF into images (is Poppler installed?): %s", error)
        return ""

    pages_text = []
    try:
        for image in images:
            pages_text.append(pytesseract.image_to_string(image, lang=config.OCR_LANGUAGES))
    except Exception as error:
        log.warning("OCR failed (is Tesseract installed?): %s", error)
    return "\n\n".join(pages_text)


def pdf_to_text(path):
    """Get the text of a PDF: text layer first, OCR only if the PDF looks scanned.
    Returns (text, method) where method is 'text_layer', 'ocr' or 'needs_ocr'
    (no text layer and OCR not available)."""
    try:
        text, nb_pages, _ = extract_text_with_pdfplumber(path)
    except Exception as error:
        log.warning("pdfplumber could not read %s: %s", path, error)
        text, nb_pages = "", 1

    chars_per_page = len(text.strip()) / max(nb_pages, 1)
    if chars_per_page >= config.OCR_MIN_CHARS_PER_PAGE:
        return text, "text_layer"

    log.info("Little text found in %s, trying OCR", path)
    ocr_text = extract_text_with_ocr(path)
    if len(ocr_text.strip()) > len(text.strip()):
        return ocr_text[:config.MAX_TEXT_CHARS], "ocr"
    log.warning("No text layer in %s and no OCR result: this PDF needs OCR", path)
    return text, "needs_ocr"


def process_pdfs(pdf_urls, source_name):
    """For one call: download its PDFs, extract their text and save it in a .txt next to each PDF.
    Returns two lists: the .txt paths and the method used for each PDF."""
    txt_paths = []
    methods = []
    for url in pdf_urls[:config.MAX_PDFS_PER_CALL]:
        pdf_path = download_pdf(url, source_name)
        if pdf_path is None:
            continue
        text, method = pdf_to_text(pdf_path)
        txt_path = pdf_path[:-4] + ".txt"
        with open(txt_path, "w", encoding="utf-8") as file:
            file.write(text)
        txt_paths.append(txt_path)
        methods.append(method)
    return txt_paths, methods
