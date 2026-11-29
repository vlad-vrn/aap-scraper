"""
Scraper for the ANR (Agence nationale de la recherche).

Main route: the official RSS feed of the calls, https://anr.fr/rss/?aap
(about 20 calls: open calls and pre-announcements). For each call of the feed we open its
page (https://anr.fr/fr/detail/call/<id>), which contains the full text, the PDFs
(call text, annexes) and a calendar: one <div class="task"> per step ("Ouverture :",
"Fermeture :"...), whose attribute data-date gives the exact date in ISO format,
e.g. data-date="2027-01-28T11:00:00+01:00".

robots.txt of anr.fr says "Disallow: /rss/", while ANR's own website invites people to
subscribe to the feed. The tutor decided on 24/11/2026 to use the RSS feed
(config.ANR_RSS_APPROVED): the request is made with a robots_override, written in the log.
The call pages and the PDFs under /fileadmin/ are allowed by robots.txt.

Fallback (if ANR_RSS_APPROVED is False): the listing page https://anr.fr/fr/appels/
("Appels en cours et à venir", all calls on one page). On this page, each call is a block with:
  - a type line ("Appel à projets spécifique", "France 2030"),
  - a period line ("16/11/2026 - 25/05/2027" or "Novembre 2026 - Juin 2027"),
  - a <h2> title with a link to the call page (URL containing "/call/"),
  - a short summary, and sometimes the label "Pré-annonce".

Closed calls (deadline passed) are not kept, and their PDFs are not downloaded.

Run alone for a quick test:  python -m scrapers.anr
"""
import re
import logging
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

import config
from utils import http_client, html_tools
from utils.dates import find_dates, month_of
from utils.storage import new_record, to_iso_date, set_state, today_iso, CLOSED, UPCOMING, UNKNOWN
from scrapers.common import add_page_details, add_pdfs

log = logging.getLogger(__name__)

SOURCE = "anr"
RSS_URL = "https://anr.fr/rss/?aap"
RSS_REASON = "ANR RSS feed approved by the tutor on 24/11/2026"
LIST_URL = "https://anr.fr/fr/appels/"

DATE_RANGE = re.compile(r"(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4})")
EXACT_DATE = re.compile(r"\d{2}/\d{2}/\d{4}")
CALL_ID = re.compile(r"/detail/call/([^/?#]+)")

# Labels of the calendar steps on a call page. Most ANR calls do not write "Fermeture" but
# "Limite de dépôt des pré-propositions : 01/02/2027" then "... des propositions détaillées".
OPENING_LABELS = ["ouverture"]
DEADLINE_LABELS = ["fermeture", "clôture", "cloture", "limite", "dépôt", "depot", "soumission",
                   "candidature", "deadline"]

# Read by main.py for the run statistics
last_fetched = 0
last_error = ""


# ---------- RSS feed ----------

def parse_rss(xml_text):
    """Read the RSS feed: one dict per call (title, link, id, published, description)."""
    root = ET.fromstring(xml_text)
    items = []
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        published = (item.findtext("pubDate") or "").strip()
        match = CALL_ID.search(link)
        items.append({
            "title": html_tools.html_to_text(item.findtext("title") or ""),
            "link": link,
            "id": match.group(1) if match else link,
            "published": rss_date(published),
            "description": html_tools.html_to_text(item.findtext("description") or ""),
        })
    return items


def rss_date(text):
    """The feed gives ISO dates ('2026-11-23T11:19:39.000Z'), some feeds give RFC 822 dates."""
    if not text:
        return ""
    iso_date = to_iso_date(text.replace("Z", "+00:00"))
    if iso_date:
        return iso_date
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError):
        return ""


def item_to_record(item):
    """Turn one item of the RSS feed into a row with the common format."""
    record = new_record(SOURCE)
    record["funder"] = "ANR"
    record["title"] = item["title"]
    record["url"] = item["link"]
    record["source_id"] = item["id"]
    record["summary"] = item["description"]
    return record


def records_from_rss():
    """Download the RSS feed and return the rows (without the details of the call pages)."""
    response = http_client.get(RSS_URL, robots_override=RSS_REASON)
    if response is None:
        return []
    items = parse_rss(response.content.decode("utf-8", errors="replace"))
    log.info("ANR: %d calls in the RSS feed", len(items))
    return [item_to_record(item) for item in items]


# ---------- listing page (fallback) ----------

def find_card_block(h2):
    """Climb up from a call title to the HTML block holding this call only (type, dates, summary).
    We stop just before reaching a block that contains several titles, i.e. several calls."""
    block = h2
    for _ in range(4):
        parent = block.parent
        if parent is None:
            break
        if len(parent.find_all("h2")) > 1:
            break
        block = parent
    return block


def get_call_cards(soup):
    """Find every call of the listing page. A call = a <h2> containing a link to a '/call/' page."""
    cards = []
    for h2 in soup.find_all("h2"):
        link = h2.find("a", href=True)
        if link is None or "/call/" not in link["href"]:
            continue
        block = find_card_block(h2)
        cards.append({
            "title": link.get_text(" ", strip=True),
            "url": urljoin(LIST_URL, link["href"]),
            "text": block.get_text("\n", strip=True),
            "period": read_period(block),
        })
    return cards


def read_period(block):
    """Read the period of a card, e.g. '16/11/2026 - 25/05/2027' or 'Novembre 2026 - Juin 2027'.
    It is in <div class="date">, where the two dates are on separate lines of the HTML:
    we join all the words with single spaces so that DATE_RANGE can find the two dates."""
    date_block = block.find(class_="date")
    if date_block is None:
        return ""
    words = date_block.get_text(" ").split()
    return " ".join(words)


def read_summary(card_text, title):
    """The summary is the longest line of the card (other lines are short labels or links)."""
    best = ""
    for line in card_text.splitlines():
        if line == title or line.startswith("Plus de détails"):
            continue
        if len(line) > len(best):
            best = line
    return best


def card_to_record(card):
    """Turn one card of the listing page into a row with the common format."""
    record = new_record(SOURCE)
    record["funder"] = "ANR"
    record["title"] = card["title"]
    record["url"] = card["url"]
    record["source_id"] = card["url"].rstrip("/").split("/")[-1]
    record["call_type"] = card["text"].splitlines()[0]
    record["summary"] = read_summary(card["text"], card["title"])

    if "pré-annonce" in card["text"].lower():
        record["status"] = "pré-annonce"
    else:
        record["status"] = "ouvert"

    period = card["period"]
    record["dates_text"] = period
    match = DATE_RANGE.search(period)
    if match:
        record["opening_date"] = to_iso_date(match.group(1))
        record["deadline"] = to_iso_date(match.group(2))
    return record


def records_from_listing():
    """Download the listing page and return the rows (without the details of the call pages)."""
    response = http_client.get(LIST_URL)
    if response is None:
        return []
    cards = get_call_cards(html_tools.parse_html(response.text))
    log.info("ANR: %d calls found on the listing page", len(cards))
    return [card_to_record(card) for card in cards]


# ---------- call page ----------

def read_calendar(soup):
    """Read the calendar of a call page: a list of (label, iso_date) for each step,
    e.g. ('Fermeture :', '2027-01-28T11:00:00+01:00').
    For a pre-announcement the page only shows a month ('Février 2027') but data-date
    holds an estimated day: such steps are skipped, we only keep the dates shown as dd/mm/yyyy."""
    steps = []
    for task in soup.find_all("div", class_="task"):
        if not EXACT_DATE.search(task.get_text(" ")):
            continue
        title = task.find(class_="task-title")
        if title is None:
            label = ""
        else:
            label = title.get_text(" ", strip=True)
        steps.append((label, task.get("data-date", "")))
    return steps


def label_contains(label, words):
    """Tell if a calendar label contains one of the given words (case-insensitive)."""
    lower_label = label.lower()
    for word in words:
        if word in lower_label:
            return True
    return False


def add_calendar_dates(record, soup):
    """Use the calendar of the call page to set the exact opening date and deadline.
    These dates are more precise than the period of the listing page, so they replace it.
    If there are several deadlines (pre-proposals, then full proposals), we keep the first one:
    it is the last day a new team can apply (the next steps are only for the selected teams).
    All the steps stay readable in dates_text.
    If the page has no usable calendar, the dates are searched in the text of the page."""
    steps = read_calendar(soup)
    opening = ""
    deadline = ""
    for label, iso_date in steps:
        if label_contains(label, OPENING_LABELS):
            if not opening:
                opening = to_iso_date(iso_date)
        elif label_contains(label, DEADLINE_LABELS) and not deadline:
            deadline = to_iso_date(iso_date)
    if steps and not deadline:
        log.warning("ANR: calendar with exact dates but no known deadline label: %s %s", record["url"], steps)
    if not deadline:
        text_opening, deadline = find_dates(record["dates_text"].replace(" | ", "\n"))
        opening = opening or text_opening

    if opening:
        record["opening_date"] = opening
    if deadline:
        record["deadline"] = deadline


def approximate_state(record):
    """Pre-announcements only give months ("Ouverture : Décembre 2026", "Fermeture : Février 2027").
    They are not exact dates, so opening_date / deadline stay empty, but the state can still
    be known: 'upcoming' if the opening month is still to come, 'closed' if the closing month is past."""
    this_month = today_iso()[:7]
    opening_month = ""
    closing_month = ""
    for line in record["dates_text"].split(" | "):
        if label_contains(line, OPENING_LABELS) and not opening_month:
            opening_month = month_of(line)
        elif label_contains(line, DEADLINE_LABELS) and not closing_month:
            closing_month = month_of(line)
    if closing_month and closing_month < this_month:
        return CLOSED
    if opening_month and opening_month > this_month:
        return UPCOMING
    if opening_month or closing_month:
        return UPCOMING if record["status"] == "pré-annonce" else UNKNOWN
    return UNKNOWN


def add_status(record):
    """Status as shown by ANR: 'pré-annonce' when the page says so, otherwise 'ouvert'."""
    if record["status"]:
        return
    text = (record["title"] + " " + record["page_text"][:3000]).lower()
    if "pré-annonce" in text or "pre-annonce" in text:
        record["status"] = "pré-annonce"
    else:
        record["status"] = "ouvert"


def scrape(max_items=None, with_pdfs=True):
    """Collect the ANR calls: RSS feed (or listing page), then each call page and its PDFs."""
    global last_fetched, last_error
    last_fetched, last_error = 0, ""

    if config.ANR_RSS_APPROVED:
        records = records_from_rss()
    else:
        records = records_from_listing()
    last_fetched = len(records)
    if max_items:
        records = records[:max_items]

    kept = []
    for record in records:
        listing_dates = record["dates_text"]
        try:
            soup = add_page_details(record, SOURCE, with_pdfs=False)
        except http_client.Blocked as error:
            last_error = "Blocked: " + str(error)
            log.error("ANR refused us (%s): stopping this source", error)
            break
        if soup is not None:
            add_calendar_dates(record, soup)
        # Keep the period of the listing in front of the detailed date lines
        if listing_dates:
            record["dates_text"] = listing_dates + " | " + record["dates_text"]
        add_status(record)
        if set_state(record) == UNKNOWN:
            record["state"] = approximate_state(record)
        if record["state"] == CLOSED:
            continue
        kept.append(record)
        log.info("ANR: %s", record["title"][:80])
        if with_pdfs:
            try:
                add_pdfs(record, SOURCE)
            except http_client.Blocked as error:
                last_error = "Blocked: " + str(error)
                log.error("ANR refused us (%s): stopping this source", error)
                break
    return kept


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    for row in scrape(max_items=3, with_pdfs=False):
        print(row["title"], "|", row["opening_date"], "->", row["deadline"], "|", row["pdf_urls"][:100])
