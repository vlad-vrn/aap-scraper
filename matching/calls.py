import os
import csv
import glob
import logging

from utils.storage import today_iso
from extraction.field_extractor import load_call_text
from matching import settings

log = logging.getLogger(__name__)

CLOSED_STATUSES = ["clos", "closed"]
MISSING_CATEGORY = "non renseigné"


def latest_calls_csv(folder=settings.CALLS_DIR):
    files = sorted(glob.glob(os.path.join(folder, "aap_*.csv")))
    if not files:
        return None
    return files[-1]


def call_id(row):
    return row.get("source", "") + ":" + row.get("source_id", "")


def is_open(row, today):
    if row.get("status", "").strip().lower() in CLOSED_STATUSES:
        return False
    deadline = row.get("deadline", "")
    return not deadline or deadline >= today


def call_text(row):
    parts = [row.get("title", ""), row.get("summary", ""), load_call_text(row)]
    return "\n".join(part for part in parts if part)


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def load_calls(path, category_column=settings.CATEGORY_COLUMN):
    today = today_iso()
    calls = []
    seen = set()
    closed = 0
    for row in read_rows(path):
        identifier = call_id(row)
        if identifier in seen:
            continue
        seen.add(identifier)
        if not is_open(row, today):
            closed += 1
            continue
        calls.append({
            "id": identifier,
            "source": row.get("source", ""),
            "title": row.get("title", ""),
            "funder": row.get("funder", ""),
            "call_type": row.get("call_type", ""),
            "status": row.get("status", ""),
            "deadline": row.get("deadline", ""),
            "url": row.get("url", ""),
            "category": row.get(category_column, "") or MISSING_CATEGORY,
            "text": call_text(row),
        })
    log.info("%d open calls loaded from %s (%d closed or past deadline left out)", len(calls), path, closed)
    return calls


def call_titles(path):
    titles = {}
    for row in read_rows(path):
        titles.setdefault(call_id(row), row.get("title", ""))
    return titles
