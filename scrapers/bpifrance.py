"""
Scraper for Bpifrance ("Appels à projets et concours").

Listing page: https://www.bpifrance.fr/nos-appels-a-projets-concours
Bpifrance has no API and no RSS feed, so we read the HTML of the listing pages
(?page=0, ?page=1...). Each call is a card <div class="article-card"> that already gives:
  - the title and the link to the call page (<h3><a>),
  - the period ("01/10/2026 au 01/12/2026") in .card-date,
  - a short summary (.desc p) and the type ("Appels à projets", "Concours") in .rubrique.

Bpifrance protects its site against bots (automated browsers get HTTP 403 from CloudFront).
So we stay light:
  - plain HTTP requests, 5 seconds between two pages (config.BPIFRANCE_DELAY_SECONDS),
  - listing pages only: about 3 requests for the ~22 calls. Opening every call page and its
    PDFs is possible (config.BPIFRANCE_OPEN_CALL_PAGES) but off by default,
  - at the first 403 we stop and keep what was already collected.
robots.txt is checked automatically by utils/http_client.py (the listing pages are allowed).
The CGU of the site must also be checked by hand before running it every week.

Run alone for a quick test:  python -m scrapers.bpifrance
"""
import re
import logging
from urllib.parse import urljoin

import config
from utils import http_client, html_tools
from utils.storage import new_record, to_iso_date, set_state, CLOSED
from scrapers.common import add_page_details

log = logging.getLogger(__name__)

SOURCE = "bpifrance"
BASE_URL = "https://www.bpifrance.fr"
LIST_URL = BASE_URL + "/nos-appels-a-projets-concours"
CALL_PATH = "/nos-appels-a-projets-concours/"
MAX_LIST_PAGES = 15  # safety limit, in case the pagination never stops

PERIOD = re.compile(r"(\d{1,2}/\d{1,2}/\d{4})(?:\s*au\s*(\d{1,2}/\d{1,2}/\d{4}))?")

# Read by main.py for the run statistics
last_fetched = 0
last_error = ""


def clean_url(href):
    """Make a link absolute and remove what comes after ? or # (so duplicates are detected)."""
    url = urljoin(BASE_URL, href)
    url = url.split("#")[0].split("?")[0]
    return url.rstrip("/")


def two_digits(date_text):
    """'1/9/2026' -> '01/09/2026', the format that to_iso_date() reads."""
    day, month, year = date_text.split("/")
    return day.zfill(2) + "/" + month.zfill(2) + "/" + year


def text_of(card, selector):
    element = card.select_one(selector)
    if element is None:
        return ""
    return element.get_text(" ", strip=True)


def card_to_record(card):
    """Turn one card of a listing page into a row with the common format (None if not a call)."""
    link = card.select_one("h3 a[href]")
    if link is None:
        return None
    url = clean_url(link["href"])
    if CALL_PATH not in url + "/" or url == LIST_URL:
        return None

    record = new_record(SOURCE)
    record["funder"] = "Bpifrance"
    record["url"] = url
    record["source_id"] = url.split("/")[-1]
    record["title"] = link.get_text(" ", strip=True)
    record["call_type"] = text_of(card, ".rubrique")
    record["summary"] = text_of(card, ".desc p")

    period = text_of(card, ".card-date")
    record["dates_text"] = period
    match = PERIOD.search(period)
    if match:
        record["opening_date"] = to_iso_date(two_digits(match.group(1)))
        if match.group(2):
            record["deadline"] = to_iso_date(two_digits(match.group(2)))
    return record


def parse_list_page(html):
    """Read one listing page and return its calls (rows with the common format)."""
    soup = html_tools.parse_html(html)
    records = []
    for card in soup.select("div.article-card"):
        record = card_to_record(card)
        if record is not None:
            records.append(record)
    return records


def collect_calls(max_items):
    """Go through the listing pages until a page brings no new call. Stops at the first 403."""
    global last_error
    calls = {}
    for page_number in range(MAX_LIST_PAGES):
        try:
            response = http_client.get(LIST_URL, params={"page": page_number},
                                       delay=config.BPIFRANCE_DELAY_SECONDS)
        except http_client.Blocked as error:
            last_error = "Blocked: " + str(error)
            log.error("Bpifrance refused us (%s): stopping, %d calls kept", error, len(calls))
            break
        if response is None:
            break

        new_calls = 0
        for record in parse_list_page(response.text):
            if record["source_id"] not in calls:
                calls[record["source_id"]] = record
                new_calls += 1

        log.info("Bpifrance: listing page %d -> %d new calls", page_number, new_calls)
        if new_calls == 0:
            break  # nothing new: we reached the last page
        if max_items and len(calls) >= max_items:
            break
    return list(calls.values())


def scrape(max_items=None, with_pdfs=True):
    """Collect the Bpifrance calls that are not closed, from the listing pages."""
    global last_fetched, last_error
    last_fetched, last_error = 0, ""

    records = collect_calls(max_items)
    last_fetched = len(records)
    log.info("Bpifrance: %d calls found", len(records))
    if max_items:
        records = records[:max_items]

    kept = []
    for record in records:
        if set_state(record) == CLOSED:
            continue
        kept.append(record)

    if config.BPIFRANCE_OPEN_CALL_PAGES:
        for record in kept:
            try:
                add_page_details(record, SOURCE, with_pdfs, delay=config.BPIFRANCE_DELAY_SECONDS)
            except http_client.Blocked as error:
                last_error = "Blocked: " + str(error)
                log.error("Bpifrance refused us on a call page (%s): stopping the call pages", error)
                break
    return kept


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    for row in scrape(max_items=3, with_pdfs=False):
        print(row["title"], "|", row["opening_date"], "->", row["deadline"], "|", row["summary"][:80])
