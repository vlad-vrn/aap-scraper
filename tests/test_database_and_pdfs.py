"""SQLite storage (no duplicates, change detection, statistics) and long PDFs."""
from pathlib import Path

import pytest

from utils.database import Database
from utils.pdf_tools import extract_text_with_pdfplumber, pdf_to_text
from utils.storage import new_record


def a_call():
    record = new_record("anr")
    record["source_id"] = "2019"
    record["title"] = "LabEx 2030"
    record["deadline"] = "2027-02-02"
    return record


def test_insert_then_unchanged_then_updated():
    db = Database(":memory:")
    run = db.start_run()
    call = a_call()
    assert db.upsert_calls([call], run) == {"inserted": 1, "updated": 0, "unchanged": 0}
    call["collected_at"] = "2026-12-01T10:00:00"            # a new run: not a change of the call
    assert db.upsert_calls([call], run) == {"inserted": 0, "updated": 0, "unchanged": 1}
    call["deadline"] = "2027-03-01"                         # the deadline moved: a real change
    assert db.upsert_calls([call], run) == {"inserted": 0, "updated": 1, "unchanged": 0}
    assert db.conn.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == 1
    assert db.conn.execute("SELECT deadline FROM calls").fetchone()[0] == "2027-03-01"


def test_run_statistics():
    db = Database(":memory:")
    run = db.start_run()
    db.save_stats(run, "anr", {"fetched": 20, "kept": 17, "inserted": 17, "updated": 0, "unchanged": 0,
                               "requests": 40, "duration_s": 95.2, "error": None})
    db.finish_run(run, "ok")
    row = db.conn.execute("SELECT * FROM run_stats").fetchone()
    assert row["source"] == "anr" and row["fetched"] == 20 and row["kept"] == 17
    assert db.conn.execute("SELECT status FROM runs").fetchone()[0] == "ok"


# The two real ANR PDFs are not in the repository (too big): these tests run where they exist.
ANR_DIR = Path(__file__).resolve().parents[2] / "Proof_sources" / "anr"
LONG_PDF = ANR_DIR / "anr-aapg-2027-guide-v1.0.pdf"            # 66 pages, real text
IMAGE_PDF = ANR_DIR / "france2030-aap-labex-2030-2026.pdf"      # 20 pages, text drawn as images


@pytest.mark.skipif(not LONG_PDF.exists(), reason="real ANR PDF not available")
def test_long_pdf_page_and_character_limits():
    text, read_pages, total = extract_text_with_pdfplumber(str(LONG_PDF), max_pages=10, max_chars=200_000)
    assert total == 66 and read_pages == 10
    assert "AAPG" in text or "Appel" in text
    short, _, _ = extract_text_with_pdfplumber(str(LONG_PDF), max_pages=80, max_chars=5_000)
    assert len(short) <= 5_000


@pytest.mark.skipif(not IMAGE_PDF.exists(), reason="real ANR PDF not available")
def test_image_only_pdf_is_flagged(monkeypatch):
    from utils import pdf_tools
    monkeypatch.setattr(pdf_tools, "extract_text_with_ocr", lambda path: "")   # as without Tesseract
    _, method = pdf_to_text(str(IMAGE_PDF))
    assert method == "needs_ocr"
