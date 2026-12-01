"""
Scraper for the Région Île-de-France, through its open data.

Dataset "Aides et appels à projets de la Région" (the one used to build
https://www.iledefrance.fr/aides-et-appels-a-projets), published on data.iledefrance.fr.
We download the whole dataset as JSON: no HTML scraping needed.

The documents of each aid (PDF, Word, Excel...) are in a second dataset,
"documents-publics-des-aides-regionales", linked by the administrative reference of the aid.
We keep only the PDFs, "Document d'information" first (the "Document nécessaire" are
mostly forms to fill in).

The column names below were checked on 16/11/2026. If the Region changes them, run:
    python -m scrapers.region_idf --columns
The dataset has no column for the type nor the status of an aid:
call_type stays empty, and the status is computed from the dates (see compute_status).
All the dates are given in UTC (e.g. "2026-08-31T22:00:00+00:00" = 1 September, midnight
in Paris): to_iso_date() converts them to Paris time.

Warning: this dataset contains ALL the aids of the Region (sport, culture, companies...),
not only research, and also the closed ones (status "clos"). Only ~31 of ~357 aids concern
research or higher education, so we keep the aids whose theme is EXACTLY one of RESEARCH_THEMES
(config.IDF_RESEARCH_ONLY). A word search for "recherche" would be wrong: it also matches
"Éducation & recherche : Lycée" (high-school aids). Closed aids are not kept.

robots.txt: data.iledefrance.fr says "Disallow: /api/" for all robots, and the region website
forbids every URL containing "recherche". The open data API is the only usable route, so this
source is OFF until the tutor approves it (set AAP_IDF_API_APPROVED=1, see config.py). Then the
requests are made with a robots_override, written in the log. The data.gouv.fr copy of the
dataset is not a way around it: its download links point to the same /api/ address, and
data.gouv.fr's own robots.txt forbids its /api/1/datasets/r/ redirect links.

Run alone for a quick test:  python -m scrapers.region_idf
"""
import sys
import logging

import config
from utils import http_client, html_tools, pdf_tools
from utils.dates import find_dates
from utils.storage import new_record, to_iso_date, join_list, today_iso, set_state, CLOSED

log = logging.getLogger(__name__)

SOURCE = "region_idf"

# Official open data API (Opendatasoft)
DATA_URL = "https://data.iledefrance.fr/api/explore/v2.1/catalog/datasets/aides-appels-a-projets/exports/json"
DOCUMENTS_URL = ("https://data.iledefrance.fr/api/explore/v2.1/catalog/datasets/"
                 "documents-publics-des-aides-regionales/exports/json")
WEBSITE_URL = "https://www.iledefrance.fr/aides-et-appels-a-projets"
ROBOTS_REASON = "open data API use approved by the tutor (AAP_IDF_API_APPROVED=1)"

# Columns of the dataset
ID_COLUMN = "reference_administrative"
TITLE_COLUMNS = ["titre_alternatif_de_l_aide", "nom_de_l_aide_de_la_demarche"]  # first non-empty one
SUMMARY_COLUMNS = ["chapo_txt", "entete"]
OPENING_COLUMN = "date_ouverture"
DEADLINE_COLUMN = "date_cloture"
NEXT_CAMPAIGN_COLUMN = "datedebutfuturcampagne"
URL_COLUMN = "url_descriptif"
# Text columns where a deadline may be written when date_cloture is empty
TEXT_DATE_COLUMNS = ["chapo_txt", "objectif_txt", "modalite_txt", "demarches_txt", "notes_txt"]
THEME_COLUMN = "theme"

# Exact themes of the research and higher education aids (checked on 23/11/2026)
RESEARCH_THEMES = [
    "Éducation & recherche : Recherche",
    "Éducation & recherche : Enseignement supérieur",
    "Enseignement supérieur",
]

# Technical columns (identifiers, codes, duplicates) left out of page_text
TECHNICAL_COLUMNS = ["id_aide", "id_theme", "id_publics", "porteur_siren", "competences",
                     "recup_id_thm", "presence_ref", "qui", "libelle", "date"]

# Read by main.py for the run statistics
last_fetched = 0
last_error = ""


def download_json(urls):
    """Download a dataset as a list of dicts, trying each URL in turn ([] if they all fail)."""
    for url in urls:
        response = http_client.get(url, robots_override=ROBOTS_REASON)
        if response is None:
            continue
        try:
            rows = response.json()
        except ValueError:
            log.warning("Région IDF: invalid JSON at %s", url)
            continue
        if isinstance(rows, list):
            return rows
    return []


def download_rows():
    """Download the dataset of the aids (one dict per aid)."""
    return download_json([DATA_URL])


def themes_of(row):
    """The themes of an aid as a list. The JSON export gives a list, the CSV export 'a, b'."""
    value = row.get(THEME_COLUMN)
    if isinstance(value, list):
        return [str(theme).strip() for theme in value if str(theme).strip()]
    themes = []
    for theme in to_text(value).split(","):
        if theme.strip():
            themes.append(theme.strip())
    return themes


def is_research(row):
    """True if one of the themes of the aid is exactly a research / higher education theme."""
    for theme in themes_of(row):
        if theme in RESEARCH_THEMES:
            return True
    return False


def download_pdf_links():
    """Download the documents dataset and return {administrative reference: [PDF URLs]}.
    For each aid, the information documents come before the forms to fill in."""
    documents = download_json([DOCUMENTS_URL])
    information_links = {}
    other_links = {}
    for document in documents:
        if to_text(document.get("extension")).lower() != "pdf":
            continue
        reference = to_text(document.get("referenceadministrative"))
        url = to_text(document.get("doc_url"))
        if not reference or not url:
            continue
        if document.get("type_doc") == "Document d'information":
            links = information_links
        else:
            links = other_links
        if reference not in links:
            links[reference] = []
        links[reference].append(url)

    pdf_links = {}
    for links in [information_links, other_links]:
        for reference in links:
            if reference not in pdf_links:
                pdf_links[reference] = []
            pdf_links[reference].extend(links[reference])
    return pdf_links


def to_text(value):
    """Turn any value of the dataset (text, number, list, None) into a simple string."""
    if value is None:
        return ""
    if isinstance(value, list):
        parts = []
        for item in value:
            parts.append(str(item))
        return ", ".join(parts)
    return str(value)


def first_filled(row, columns):
    """Return the value of the first of these columns that is not empty ('' if none)."""
    for column_name in columns:
        value = to_text(row.get(column_name))
        if value:
            return value
    return ""


def row_to_full_text(row):
    """Gather the useful columns of the aid into one text ('column: value' per line), for the NLP step.
    Technical columns are skipped, and so is the HTML version of a column that also exists
    as plain text (e.g. 'objectif' is skipped because 'objectif_txt' exists)."""
    lines = []
    for column_name in row:
        if column_name in TECHNICAL_COLUMNS:
            continue
        if column_name + "_txt" in row:
            continue
        text = html_tools.html_to_text(to_text(row[column_name]))
        if text:
            lines.append(column_name + ": " + text)
    return "\n".join(lines)


def compute_status(opening_date, deadline):
    """Compute the status of an aid from its dates: 'à venir', 'ouvert', 'clos' or 'sans date'.
    The dates are 'YYYY-MM-DD' strings, which can be compared like dates."""
    today = today_iso()
    if deadline and deadline < today:
        return "clos"
    if opening_date and opening_date > today:
        return "à venir"
    if opening_date or deadline:
        return "ouvert"
    return "sans date"


def row_to_record(row):
    """Turn one aid of the dataset into a row with the common format."""
    record = new_record(SOURCE)
    record["funder"] = "Région Île-de-France"
    record["source_id"] = to_text(row.get(ID_COLUMN))
    record["title"] = html_tools.html_to_text(first_filled(row, TITLE_COLUMNS))
    record["summary"] = html_tools.html_to_text(first_filled(row, SUMMARY_COLUMNS))

    opening = to_text(row.get(OPENING_COLUMN))
    deadline = to_text(row.get(DEADLINE_COLUMN))
    next_campaign = to_text(row.get(NEXT_CAMPAIGN_COLUMN))
    record["opening_date"] = to_iso_date(opening)
    record["deadline"] = to_iso_date(deadline)
    deadline_note = ""
    if not record["deadline"]:
        # No closing date in the dataset: many aids are permanent, but some write it in the text
        texts = [html_tools.html_to_text(to_text(row.get(name))) for name in TEXT_DATE_COLUMNS]
        text_opening, text_deadline = find_dates("\n".join(texts))
        if text_deadline:
            record["deadline"] = text_deadline
            deadline_note = "deadline from: text of the aid"
        record["opening_date"] = record["opening_date"] or text_opening
    record["status"] = compute_status(record["opening_date"], record["deadline"])
    set_state(record)
    record["call_type"] = ", ".join(themes_of(row))

    date_lines = []
    if opening:
        date_lines.append("ouverture: " + record["opening_date"])
    if deadline:
        date_lines.append("clôture: " + record["deadline"])
    if next_campaign:
        date_lines.append("prochaine campagne: " + to_iso_date(next_campaign))
    if deadline_note:
        date_lines.append(deadline_note + " (" + record["deadline"] + ")")
    record["dates_text"] = join_list(date_lines)

    record["page_text"] = row_to_full_text(row)
    record["url"] = to_text(row.get(URL_COLUMN)) or WEBSITE_URL
    return record


def select_records(rows):
    """Keep the research aids (if IDF_RESEARCH_ONLY) that are not closed, as rows of the common format."""
    records = []
    for row in rows:
        if config.IDF_RESEARCH_ONLY and not is_research(row):
            continue
        record = row_to_record(row)
        if record["state"] == CLOSED:
            continue
        records.append(record)
    return records


def scrape(max_items=None, with_pdfs=True):
    """Collect the aids and calls of the Région Île-de-France from the open data files."""
    global last_fetched, last_error
    last_fetched, last_error = 0, ""
    if not config.IDF_API_APPROVED:
        last_error = "skipped: robots.txt of data.iledefrance.fr forbids /api/, waiting for tutor approval"
        log.warning("Région IDF %s (set AAP_IDF_API_APPROVED=1 once approved)", last_error)
        return []

    rows = download_rows()
    last_fetched = len(rows)
    records = select_records(rows)
    log.info("Région IDF: %d aids in the dataset, %d kept (research, not closed)", len(rows), len(records))
    if max_items:
        records = records[:max_items]
    if not records:
        return []

    pdf_links = {}
    if with_pdfs:
        pdf_links = download_pdf_links()
        log.info("Région IDF: PDF documents found for %d aids", len(pdf_links))

    for record in records:
        pdf_urls = pdf_links.get(record["source_id"], [])
        record["pdf_urls"] = join_list(pdf_urls)
        if with_pdfs and pdf_urls:
            txt_files, methods = pdf_tools.process_pdfs(pdf_urls, SOURCE)
            record["pdf_text_files"] = join_list(txt_files)
            record["pdf_methods"] = join_list(methods)
    return records


def print_columns():
    """Print the column names of the dataset with the first value, to update the *_COLUMN names above."""
    if not config.IDF_API_APPROVED:
        print("Région IDF is switched off (robots.txt forbids /api/): set AAP_IDF_API_APPROVED=1 once approved")
        return
    rows = download_rows()
    if not rows:
        print("Could not download the dataset")
        return
    for column_name in rows[0]:
        print(column_name, "=", to_text(rows[0][column_name])[:80])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if "--columns" in sys.argv:
        print_columns()
    else:
        for row in scrape(max_items=5, with_pdfs=False):
            print(row["source_id"], "|", row["status"], "|", row["deadline"], "|", row["title"][:70])
