"""Team database (utils/aap_db.py): scraper rows go into appels, numbers into stats_scraping."""
import json
from pathlib import Path

from utils import aap_db
from utils.storage import new_record

NOTEBOOK = Path(__file__).resolve().parent.parent / "Code_base_premierjet.ipynb"


def a_call():
    record = new_record("anr")
    record["source_id"] = "2019"
    record["title"] = "LabEx 2030"
    record["funder"] = "ANR"
    record["opening_date"] = "2026-10-15"
    record["deadline"] = "2027-02-02"
    record["state"] = "open"
    record["page_text"] = "Texte complet de la page."
    record["pdf_text_files"] = "data/pdfs/anr_2019_1.txt"
    record["url"] = "https://anr.fr/fr/detail/call/labex-2030/"
    return record


def test_notebook_and_module_use_the_same_schema():
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    first_cell = "".join(notebook["cells"][0]["source"])
    schema = first_cell.split('SCHEMA = """', 1)[1].split('"""', 1)[0]
    assert schema == aap_db.SCHEMA


def test_all_tables_are_created():
    conn = aap_db.init_db(":memory:")
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"appels", "stats_scraping", "chercheurs", "matchs", "newsletters"} <= tables


def test_call_is_inserted_with_the_new_columns():
    conn = aap_db.init_db(":memory:")
    assert aap_db.sauver_appels(conn, [a_call()]) == {"saved": 1, "skipped": 0}
    row = conn.execute("""SELECT source, financeur, type_appel, titre, description, date_ouverture,
                                 date_cloture, etat, source_id, texte_pdf, date_maj FROM appels""").fetchone()
    assert row == ("anr", "ANR", "national", "LabEx 2030", "Texte complet de la page.", "2026-10-15",
                   "2027-02-02", "open", "2019", "data/pdfs/anr_2019_1.txt", None)


def test_same_url_next_week_updates_instead_of_duplicating():
    conn = aap_db.init_db(":memory:")
    call = a_call()
    aap_db.sauver_appels(conn, [call])
    # the NLP step filled the eligibility criteria in between: the scraper must not erase them
    conn.execute("UPDATE appels SET criteres_eligibilite = 'labos publics'")
    call["deadline"] = "2027-03-01"
    call["state"] = "closed"
    call["collected_at"] = "2026-12-14T08:00:00"
    aap_db.sauver_appels(conn, [call])
    assert conn.execute("SELECT COUNT(*) FROM appels").fetchone()[0] == 1
    row = conn.execute("SELECT date_cloture, etat, criteres_eligibilite, date_maj FROM appels").fetchone()
    assert row == ("2027-03-01", "closed", "labos publics", "2026-12-14")


def test_call_without_url_is_skipped():
    conn = aap_db.init_db(":memory:")
    call = a_call()
    call["url"] = ""
    assert aap_db.sauver_appels(conn, [call]) == {"saved": 0, "skipped": 1}


def test_stats_of_a_run_are_saved():
    conn = aap_db.init_db(":memory:")
    aap_db.sauver_stats(conn, "anr", {"fetched": 20, "kept": 12, "error": None}, "2026-12-10T09:00:00")
    aap_db.sauver_stats(conn, "bpifrance", {"fetched": 0, "kept": 0, "error": "Blocked: 429"},
                        "2026-12-10T09:00:00")
    rows = conn.execute("SELECT source, trouves, gardes, erreur FROM stats_scraping ORDER BY id").fetchall()
    assert rows == [("anr", 20, 12, None), ("bpifrance", 0, 0, "Blocked: 429")]
