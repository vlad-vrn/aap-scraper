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


def test_anr_two_step_call_uses_the_first_deadline():
    """Most ANR calls write 'Limite de dépôt des pré-propositions', not 'Fermeture'."""
    soup = html_tools.parse_html(read("anr_call_2022_two_steps.html"))
    record = anr.item_to_record({"title": "EUP OHAMR 2027", "link": "https://anr.fr/fr/detail/call/2022",
                                 "id": "2022", "published": "", "description": ""})
    anr.add_calendar_dates(record, soup)
    assert record["opening_date"] == "2026-11-18"
    assert record["deadline"] == "2027-02-01"            # pre-proposals (full proposals: 23/06/2027)


def test_anr_pre_announcement_with_months_only():
    record = anr.item_to_record({"title": "Pré-annonce ERDERA 2027", "link": "https://anr.fr/fr/detail/call/2015",
                                 "id": "2015", "published": "", "description": ""})
    record["status"] = "pré-annonce"
    record["dates_text"] = "Ouverture\xa0: Décembre 2026 | Fermeture\xa0: Juin 2027"
    anr.add_calendar_dates(record, html_tools.parse_html("<html></html>"))
    assert record["deadline"] == ""                      # no exact date published yet: nothing invented
    assert anr.approximate_state(record) == UPCOMING
    record["dates_text"] = "Ouverture\xa0: Juin 2026 | Fermeture\xa0: Octobre 2026"
    assert anr.approximate_state(record) == CLOSED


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
    two_stage = next(r for r in records if r["source_id"] == "HORIZON-CL5-2027-04-Two-Stage-D2-07")
    assert two_stage["deadline"] == "2027-04-14"           # stage 1, not stage 2 (07/10/2027)


def test_horizon_deadline_rules(monkeypatch):
    monkeypatch.setattr(horizon, "today_iso", lambda: "2027-05-01")
    assert horizon.next_deadline(["2027-03-10", "2027-09-16"]) == "2027-09-16"   # cut-offs: next one
    assert horizon.is_two_stage("HORIZON-CL6-2027-01-CIRCBIO-01-two-stage")
    assert not horizon.is_two_stage("ERC-2027-POC")


# ---------- appelsprojetsrecherche.fr ----------

def test_aggregator_keeps_open_and_recent_undated_calls():
    records, lines = aggregator.parse_csv(read("aggregator_export.csv"))
    assert lines == 132
    states = [r["state"] for r in records]
    assert CLOSED not in states
    assert states.count(OPEN) + states.count(UPCOMING) == 25   # 24 dated + 1 with an opening date only
    # 34 undated in the export: 4 have a past deadline written in their description (now dropped),
    # 1 was published more than a year ago (stale) -> 29 left without a date offline.
    # Online, the portal call pages give most of the missing dates (test_aggregator_portal_page).
    assert states.count(UNKNOWN) == 29
    from_description = [r for r in records if "deadline from: description" in r["dates_text"]]
    assert all(r["state"] != CLOSED for r in from_description)
    assert all(not r["funder"].startswith("﻿") for r in records)   # BOM removed
    assert len({r["funder"] for r in records}) > 5


def test_aggregator_stale_limit():
    records, _ = aggregator.parse_csv(read("aggregator_export.csv"), stale_after_days=30)
    assert sum(r["state"] == UNKNOWN for r in records) < 29


def test_aggregator_portal_page():
    """INCa call: no date in the CSV export, but the portal page says 'Clôture : 8 déc. 2026, 16:00'."""
    opening, deadline, partner = aggregator.parse_portal_page(read("aggregator_call_page_inca.html"))
    assert (opening, deadline) == ("2026-10-14", "2026-12-08")
    assert partner.startswith("https://www.cancer.fr/")


def test_aggregator_missing_dates_are_searched_in_order(monkeypatch):
    """Description first (no request), then the portal page, then the funder page."""
    pages = {
        "https://www.appelsprojetsrecherche.fr/appel/1": "<p><strong>Clôture :</strong> <span>2 déc. 2026</span></p>",
        "https://www.appelsprojetsrecherche.fr/appel/2": ('<p><strong>Clôture :</strong> <span></span></p>'
                                                          '<a href="https://funder.fr/call">Voir l\'appel sur le site du partenaire</a>'),
        "https://funder.fr/call": "<p>Date limite de soumission : 15 janvier 2027 à 12h</p>",
    }

    class Page:
        def __init__(self, text):
            self.text = text

    requested = []
    monkeypatch.setattr(aggregator.http_client, "get", lambda url, **kw: requested.append(url) or Page(pages[url]))
    records = []
    for number, summary in [("0", "Date limite de participation : 3 juin 2027"), ("1", ""), ("2", "")]:
        record = aggregator.new_record("aggregator")
        record["url"] = "https://www.appelsprojetsrecherche.fr/appel/" + number
        record["summary"] = summary
        records.append(record)
    aggregator.find_missing_dates(records)
    assert [r["deadline"] for r in records] == ["2027-06-03", "2026-12-02", "2027-01-15"]
    assert "description" in records[0]["dates_text"] and "portal page" in records[1]["dates_text"]
    assert "funder page https://funder.fr/call" in records[2]["dates_text"]
    assert "https://www.appelsprojetsrecherche.fr/appel/0" not in requested      # no request needed


# ---------- dates written as text ----------

def test_french_dates_in_text():
    from utils.dates import find_dates, month_of
    assert find_dates("Clôture : 8 déc. 2026, 16:00:00 UTC+1") == ("", "2026-12-08")
    assert find_dates("Ouverture : 15 oct. 2026 Clôture : 12 janv. 2027, 23:59") == ("2026-10-15", "2027-01-12")
    assert find_dates("Les appels à projets sont ouverts du 7 Janvier au 22 Mars 2026.") == ("2026-01-07", "2026-03-22")
    assert find_dates("Date limite de réponse le 1er octobre 2025, midi.") == ("", "2025-10-01")
    assert find_dates("Les porteurs pourront candidater jusqu'au 7 septembre 2026.") == ("", "2026-09-07")
    # several steps: the first deadline is the last day a new team can apply
    assert find_dates("Clôture phase 1 : 13 janvier 2027\nClôture phase 2 : 18 mai 2027")[1] == "2027-01-13"
    # a date without a deadline word is not a deadline
    assert find_dates("Le colloque se tiendra le 18 novembre 2026.") == ("", "")
    assert find_dates("Un projet novateur pour 2026") == ("", "")
    assert month_of("Fermeture : Février 2027") == "2027-02"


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


def test_idf_deadline_written_in_the_text():
    row = {"reference_administrative": "1", "nom_de_l_aide_de_la_demarche": "Aide test",
           "theme": "Éducation & recherche : Recherche", "date_ouverture": "", "date_cloture": "",
           "demarches_txt": "Les dossiers sont à déposer avant le 15 mars 2027 sur mesdemarches."}
    record = region_idf.row_to_record(row)
    assert record["deadline"] == "2027-03-15"
    assert "deadline from: text of the aid" in record["dates_text"]


def test_idf_is_skipped_until_approved(monkeypatch):
    import config
    monkeypatch.setattr(config, "IDF_API_APPROVED", False)
    assert region_idf.scrape() == []                       # no request: the network is refused in tests
    assert region_idf.last_error.startswith("skipped")
