"""
Scraper for appelsprojetsrecherche.fr, a portal that gathers the calls of ~24 French research
funders (ANR, INCa, ADEME, Inserm, Anses, IRESP...).

No HTML scraping here: the site offers an official CSV export of all its calls,
https://www.appelsprojetsrecherche.fr/export-csv (UTF-8 with a BOM, ";" separator, ~130 rows).
We keep the calls that are not closed. A call without any date is kept with the state
"unknown", unless it was published more than config.STALE_AFTER_DAYS days ago (old and undated).

robots.txt forbids /uploads/ (the attached files): we only use the CSV and keep the links.

Run alone for a quick test:  python -m scrapers.aggregator
"""
import csv
import io
import logging
from datetime import date, timedelta

import config
from utils import http_client, html_tools
from utils.storage import new_record, to_iso_date, set_state, today_iso, CLOSED, UNKNOWN

log = logging.getLogger(__name__)

SOURCE = "aggregator"
EXPORT_URL = "https://www.appelsprojetsrecherche.fr/export-csv"

# Read by main.py for the run statistics
last_fetched = 0
last_error = ""


def column(row, name):
    """Value of a column. The file starts with a BOM (and some cells too): we remove it."""
    for key, value in row.items():
        if key and key.lstrip("﻿").strip() == name:
            return (value or "").lstrip("﻿").strip()
    return ""


def is_stale(published, stale_after_days):
    """True if the call was published (YYYY-MM-DD) more than stale_after_days days ago."""
    if not published:
        return False
    limit = date.fromisoformat(today_iso()) - timedelta(days=stale_after_days)
    return published < limit.isoformat()


def row_to_record(row):
    """Turn one line of the CSV export into a row with the common format."""
    record = new_record(SOURCE)
    link = column(row, "Lien de l'appel à projets")
    record["title"] = column(row, "Titre")
    record["url"] = link
    record["source_id"] = link or record["title"]
    record["funder"] = column(row, "Partenaire")
    record["summary"] = html_tools.html_to_text(column(row, "Description"))
    record["opening_date"] = to_iso_date(column(row, "Date d'ouverture"))
    record["deadline"] = to_iso_date(column(row, "Date de clôture"))
    published = to_iso_date(column(row, "Date de publication"))
    date_lines = []
    for label in ["Date de publication", "Date d'ouverture", "Date de clôture",
                  "Date de mise à jour sur le portail"]:
        if column(row, label):
            date_lines.append(label + ": " + column(row, label))
    record["dates_text"] = " | ".join(date_lines)
    set_state(record)
    return record, published


def parse_csv(text, stale_after_days=None):
    """Read the CSV export. Returns (kept rows, number of lines in the file)."""
    if stale_after_days is None:
        stale_after_days = config.STALE_AFTER_DAYS
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter=";"))
    records = []
    for row in rows:
        record, published = row_to_record(row)
        if not record["title"]:
            continue
        if record["state"] == CLOSED:
            continue
        if record["state"] == UNKNOWN and is_stale(published, stale_after_days):
            continue
        records.append(record)
    return records, len(rows)


def scrape(max_items=None, with_pdfs=True):
    """Download the CSV export and return the calls that are not closed.
    (with_pdfs is accepted for consistency with the other scrapers but not used here.)"""
    global last_fetched, last_error
    last_fetched, last_error = 0, ""
    response = http_client.get(EXPORT_URL)
    if response is None:
        return []
    response.encoding = "utf-8"
    records, last_fetched = parse_csv(response.text)
    log.info("Aggregator: %d calls in the export, %d not closed", last_fetched, len(records))
    if max_items:
        records = records[:max_items]
    return records


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    for row in scrape(max_items=5):
        print(row["funder"], "|", row["state"], "|", row["deadline"], "|", row["title"][:70])
