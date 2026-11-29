"""
Scraper for appelsprojetsrecherche.fr, a portal that gathers the calls of ~24 French research
funders (ANR, INCa, ADEME, Inserm, Anses, IRESP...).

1. The site offers an official CSV export of all its calls,
   https://www.appelsprojetsrecherche.fr/export-csv (UTF-8 with a BOM, ";" separator, ~130 rows).
2. About a quarter of the calls have NO date in the export, although the exact dates exist.
   For each of them we look, in this order (config.AGGREGATOR_FIND_MISSING_DATES):
     a. in the description of the export ("Date limite de participation : 3 juin 2026"),
     b. on the call page of the portal itself (https://www.appelsprojetsrecherche.fr/appel/<id>),
        which shows "Ouverture : 14 oct. 2026" / "Clôture : 8 déc. 2026, 16:00",
     c. on the funder's own page, linked as "Voir l'appel sur le site du partenaire".
   Where the date was found is written in dates_text ("deadline from: ...").
3. We keep the calls that are not closed. A call still without any date keeps the state
   "unknown", unless it was published more than config.STALE_AFTER_DAYS days ago.

robots.txt of the portal forbids /uploads/ (the attached files) only. The funder sites are
other websites: robots.txt is checked for each of them by utils/http_client.py.

Run alone for a quick test:  python -m scrapers.aggregator
"""
import csv
import io
import re
import logging
from datetime import date, timedelta

import config
from utils import http_client, html_tools
from utils.dates import find_dates
from utils.storage import new_record, to_iso_date, set_state, today_iso, CLOSED, UNKNOWN

log = logging.getLogger(__name__)

SOURCE = "aggregator"
EXPORT_URL = "https://www.appelsprojetsrecherche.fr/export-csv"
PORTAL = "appelsprojetsrecherche.fr"
DATE_LABEL = re.compile(r"^\s*(Ouverture|Clôture|Cloture)\s*:?", re.IGNORECASE)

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
    record["published"] = to_iso_date(column(row, "Date de publication"))   # used for the stale filter
    date_lines = []
    for label in ["Date de publication", "Date d'ouverture", "Date de clôture",
                  "Date de mise à jour sur le portail"]:
        if column(row, label):
            date_lines.append(label + ": " + column(row, label))
    record["dates_text"] = " | ".join(date_lines)
    return record


def read_rows(text):
    """Read the CSV export. Returns (rows with a title, number of lines in the file)."""
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter=";"))
    records = []
    for row in rows:
        record = row_to_record(row)
        if record["title"]:
            records.append(record)
    return records, len(rows)


def add_dates(record, opening, deadline, where):
    """Fill the missing dates of a row with dates found somewhere else, and say where."""
    found = False
    if deadline and not record["deadline"]:
        record["deadline"] = deadline
        found = True
    if opening and not record["opening_date"]:
        record["opening_date"] = opening
    if found:
        log.info("Aggregator: deadline %s found in %s for: %s", deadline, where, record["title"][:70])
        note = "deadline from: " + where
        record["dates_text"] = (record["dates_text"] + " | " + note) if record["dates_text"] else note
    return found


def parse_portal_page(html):
    """Read a call page of the portal: (opening, deadline, link to the funder's page).
    The date is in the element next to the label 'Clôture :', so we read the parent block."""
    soup = html_tools.parse_html(html)
    blocks = []
    for label in soup.find_all(string=DATE_LABEL):
        holder = label.parent.parent if label.parent is not None and label.parent.parent is not None else label.parent
        blocks.append(holder.get_text(" ", strip=True))
    opening, deadline = find_dates("\n".join(blocks))
    partner_url = ""
    for link in soup.find_all("a", href=True):
        if "site du partenaire" in link.get_text(" ", strip=True).lower() and link["href"].startswith("http"):
            partner_url = link["href"]
            break
    return opening, deadline, partner_url


def find_missing_dates(records):
    """For the rows without a deadline: description, then portal page, then funder page."""
    global last_error
    portal_blocked = False
    for record in records:
        if record["deadline"]:
            continue
        opening, deadline = find_dates(record["summary"])
        if add_dates(record, opening, deadline, "description"):
            continue
        if portal_blocked or PORTAL not in record["url"]:
            continue
        try:
            response = http_client.get(record["url"])
        except http_client.Blocked as error:
            last_error = "Blocked: " + str(error)
            log.error("appelsprojetsrecherche.fr refused us (%s): no more call pages", error)
            portal_blocked = True
            continue
        if response is None:
            continue
        opening, deadline, partner_url = parse_portal_page(response.text)
        if add_dates(record, opening, deadline, "portal page"):
            continue
        if not partner_url:
            continue
        try:
            response = http_client.get(partner_url)   # another website: its own robots.txt is checked
        except http_client.Blocked as error:
            log.warning("Funder site refused us (%s), date left empty for %s", error, record["title"][:60])
            continue
        if response is None:
            continue
        opening, deadline = find_dates(html_tools.visible_text(html_tools.parse_html(response.text)))
        add_dates(record, opening, deadline, "funder page " + partner_url)


def keep_open(records, stale_after_days=None):
    """Compute the state of each row and keep the calls that are not closed nor stale."""
    if stale_after_days is None:
        stale_after_days = config.STALE_AFTER_DAYS
    kept = []
    for record in records:
        state = set_state(record)
        if state == CLOSED:
            continue
        if state == UNKNOWN and is_stale(record["published"], stale_after_days):
            continue
        kept.append(record)
    return kept


def parse_csv(text, stale_after_days=None):
    """Offline version (no request): read the export, use the descriptions for missing dates,
    keep the calls that are not closed. Returns (kept rows, number of lines in the file)."""
    records, lines = read_rows(text)
    for record in records:
        if not record["deadline"]:
            opening, deadline = find_dates(record["summary"])
            add_dates(record, opening, deadline, "description")
    return keep_open(records, stale_after_days), lines


def scrape(max_items=None, with_pdfs=True):
    """Download the CSV export, complete the missing dates, return the calls that are not closed.
    (with_pdfs is accepted for consistency with the other scrapers but not used here.)"""
    global last_fetched, last_error
    last_fetched, last_error = 0, ""
    response = http_client.get(EXPORT_URL)
    if response is None:
        return []
    response.encoding = "utf-8"
    records, last_fetched = read_rows(response.text)

    missing = sum(1 for record in records if not record["deadline"])
    if config.AGGREGATOR_FIND_MISSING_DATES:
        find_missing_dates(records)
    still_missing = sum(1 for record in records if not record["deadline"])
    log.info("Aggregator: %d calls without deadline in the export, %d found elsewhere, %d still without",
             missing, missing - still_missing, still_missing)

    records = keep_open(records)
    log.info("Aggregator: %d calls in the export, %d not closed", last_fetched, len(records))
    if max_items:
        records = records[:max_items]
    return records


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    for row in scrape(max_items=5):
        print(row["funder"], "|", row["state"], "|", row["deadline"], "|", row["title"][:70])
