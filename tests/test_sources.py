"""Each source, tested offline on real pages saved on 23/11/2026."""
import csv
import io
import json

from scrapers import aggregator, anr, bpifrance, horizon, region_idf
from utils import html_tools
from utils.pdf_tools import main_pdf_first
from utils.storage import compute_state, OPEN, UPCOMING, CLOSED, UNKNOWN
from conftest import read


def test_state_from_dates():
    assert compute_state("", "2026-11-22") == CLOSED
    assert compute_state("", "2026-11-23") == OPEN        # closes today: still open
    assert compute_state("2026-12-01", "") == UPCOMING
    assert compute_state("2026-01-01", "2027-01-01") == OPEN
    assert compute_state("", "") == UNKNOWN


# ---------- ANR ----------

def test_anr_rss_feed():
    items = anr.parse_rss(read("anr_rss_calls.xml"))
    assert len(items) == 20
    assert all(item["title"] and item["link"].startswith("https://anr.fr/fr/detail/call/") for item in items)
    assert items[0]["id"] == "2024"
    assert items[0]["published"] == "2026-11-23"


def test_anr_call_page_calendar_and_main_pdf():
    soup = html_tools.parse_html(read("anr_call_2019_rsslink.html"))
    record = anr.item_to_record({"title": "LabEx 2030", "link": "https://anr.fr/fr/detail/call/2019",
                                 "id": "2019", "published": "", "description": ""})
    anr.add_calendar_dates(record, soup)
    assert record["opening_date"] == "2026-11-10"
    assert record["deadline"] == "2027-02-02"
    pdfs = main_pdf_first(html_tools.find_pdf_links(soup, record["url"]))
    assert pdfs[0].endswith("france2030-aap-labex-2030-2026.pdf")       # call text before the rules


def test_main_pdf_first():
    urls = ["https://x.fr/annexe-budget.pdf", "https://x.fr/reglement.pdf", "https://x.fr/aapg-2027.pdf"]
    assert main_pdf_first(urls)[0] == "https://x.fr/aapg-2027.pdf"


# ---------- Bpifrance ----------

def test_bpifrance_cards():
    records = bpifrance.parse_list_page(read("bpifrance_calls_page1.html"))
    assert len(records) == 9
    coram = next(r for r in records if r["source_id"] == "appel-a-projets-coram-2025-2026")
    assert coram["opening_date"] == "2026-01-01" and coram["deadline"] == "2026-12-15"
    assert compute_state(coram["opening_date"], coram["deadline"]) == OPEN
    assert coram["url"] == "https://www.bpifrance.fr/nos-appels-a-projets-concours/appel-a-projets-coram-2025-2026"
    assert coram["funder"] == "Bpifrance" and coram["summary"]
    page2 = bpifrance.parse_list_page(read("bpifrance_calls_page2.html"))
    assert not {r["source_id"] for r in records} & {r["source_id"] for r in page2}   # page 2 = new calls


# ---------- Horizon Europe ----------

def test_horizon_results(monkeypatch):
    sample = json.loads(read("horizon_sample.json"))
    assert len(sample["results"]) == 7                     # 6 topics + 1 duplicate
    monkeypatch.setattr(horizon, "fetch_page", lambda page: (sample["results"], sample["totalResults"]))
    records = horizon.scrape()
    ids = [r["source_id"] for r in records]
    assert len(ids) == 6 and len(set(ids)) == 6            # duplicate removed
    assert all(r["state"] in (OPEN, UPCOMING) for r in records)
    battery = next(r for r in records if r["source_id"] == "HORIZON-CL5-2027-05-D2-08")
    assert battery["deadline"] == "2027-09-15" and battery["state"] == UPCOMING


# ---------- appelsprojetsrecherche.fr ----------

def test_aggregator_keeps_open_and_recent_undated_calls():
    records, lines = aggregator.parse_csv(read("aggregator_export.csv"))
    assert lines == 132
    states = [r["state"] for r in records]
    assert CLOSED not in states
    assert states.count(OPEN) + states.count(UPCOMING) == 25   # 24 dated + 1 with an opening date only
    assert states.count(UNKNOWN) == 33                          # 34 undated, minus 1 published > 1 year ago
    assert all(not r["funder"].startswith("﻿") for r in records)   # BOM removed
    assert len({r["funder"] for r in records}) > 5


def test_aggregator_stale_limit():
    records, _ = aggregator.parse_csv(read("aggregator_export.csv"), stale_after_days=30)
    assert sum(r["state"] == UNKNOWN for r in records) < 33


# ---------- Région Île-de-France ----------

def idf_rows():
    text = read("idf_sample.csv").lstrip("﻿")
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


def test_idf_exact_research_themes():
    assert not region_idf.is_research({"theme": "Éducation & recherche : Lycée"})
    assert region_idf.is_research({"theme": "Citoyenneté, Éducation & recherche : Recherche"})
    assert region_idf.is_research({"theme": ["Éducation & recherche : Enseignement supérieur"]})


def test_idf_keeps_research_aids_not_closed():
    rows = idf_rows()
    assert len(rows) == 71
    records = region_idf.select_records(rows)
    assert len(records) == 4                               # 2 open + 2 without end date
    assert all(r["state"] != CLOSED for r in records)
    assert all(r["funder"] == "Région Île-de-France" and r["source_id"] for r in records)


def test_idf_is_skipped_until_approved(monkeypatch):
    import config
    monkeypatch.setattr(config, "IDF_API_APPROVED", False)
    assert region_idf.scrape() == []                       # no request: the network is refused in tests
    assert region_idf.last_error.startswith("skipped")
