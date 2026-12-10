"""
Team database (design: Database-specific branch, notebook Code_base_premierjet.ipynb).

The SCHEMA below is the one from the notebook, with three additions for the scraper:
  - appels.etat, appels.source_id, appels.texte_pdf
  - the table stats_scraping (one row per source and per run)
The notebook uses the same SCHEMA text: keep both identical (a test checks it).

Used by main.py after each run:
    conn = init_db(config.AAP_DB_PATH)
    sauver_appels(conn, records)            # calls of one source -> table appels
    sauver_stats(conn, "anr", stats, when)  # numbers of one source -> stats_scraping
"""
import logging
import sqlite3
from datetime import date

log = logging.getLogger("aap_db")

SCHEMA = """
PRAGMA foreign_keys = ON;

-- 1. Appels à projets (sortie du scraping)
CREATE TABLE IF NOT EXISTS appels (
    id                    INTEGER PRIMARY KEY,
    url                   TEXT UNIQUE NOT NULL,   -- sert à dédupliquer
    source                TEXT,                   -- ANR, BPI, Horizon Europe, regional, agregateur
    financeur             TEXT,
    type_appel            TEXT,                   -- national, regional, europeen, international
    titre                 TEXT NOT NULL,
    description           TEXT,
    criteres_eligibilite  TEXT,
    date_ouverture        TEXT,                   -- format ISO : YYYY-MM-DD
    date_cloture          TEXT,
    etat                  TEXT,                   -- open, upcoming, closed, unknown (calcule par le scraper)
    source_id             TEXT,                   -- code de l'appel sur le site (slug, topic Horizon...)
    texte_pdf             TEXT,                   -- fichiers .txt du texte des PDF (separes par " | ")
    date_scraping         TEXT NOT NULL,
    date_maj              TEXT
);

-- 2. Chercheurs et leur profil (sources : pages MISTIC, 2EMARK, STARCS, ESILV)
CREATE TABLE IF NOT EXISTS chercheurs (
    id           INTEGER PRIMARY KEY,
    nom          TEXT NOT NULL,
    email        TEXT UNIQUE,
    equipe       TEXT,                            -- MISTIC, 2EMARK, STARCS...
    url_profil   TEXT,
    description  TEXT,                            -- bio / axes de recherche
    date_maj     TEXT
);

CREATE TABLE IF NOT EXISTS publications (
    id            INTEGER PRIMARY KEY,
    chercheur_id  INTEGER NOT NULL REFERENCES chercheurs(id) ON DELETE CASCADE,
    titre         TEXT NOT NULL,
    resume        TEXT,
    annee         INTEGER,
    UNIQUE (chercheur_id, titre)
);

-- 3. Embeddings (vecteurs generes par le NLP, stockes en BLOB)
CREATE TABLE IF NOT EXISTS embeddings_appels (
    id           INTEGER PRIMARY KEY,
    appel_id     INTEGER NOT NULL REFERENCES appels(id) ON DELETE CASCADE,
    modele       TEXT NOT NULL,                   -- nom du modele utilise
    dimension    INTEGER NOT NULL,                -- ex. 384
    vecteur      BLOB NOT NULL,                   -- float32 serialise
    date_calcul  TEXT NOT NULL,                   -- format ISO : YYYY-MM-DD
    UNIQUE (appel_id, modele)
);

CREATE TABLE IF NOT EXISTS embeddings_chercheurs (
    id             INTEGER PRIMARY KEY,
    chercheur_id   INTEGER NOT NULL REFERENCES chercheurs(id) ON DELETE CASCADE,
    modele         TEXT NOT NULL,
    dimension      INTEGER NOT NULL,
    vecteur        BLOB NOT NULL,
    date_calcul    TEXT NOT NULL,
    UNIQUE (chercheur_id, modele)
);

-- 4. Matching appel <-> chercheur
CREATE TABLE IF NOT EXISTS matchs (
    id               INTEGER PRIMARY KEY,
    appel_id         INTEGER NOT NULL REFERENCES appels(id) ON DELETE CASCADE,
    chercheur_id     INTEGER NOT NULL REFERENCES chercheurs(id) ON DELETE CASCADE,
    score            REAL NOT NULL,               -- similarite cosinus
    eligible         INTEGER,                     -- NULL = non verifie, 0 = non, 1 = oui
    explication      TEXT,                        -- "pourquoi cet appel est pertinent"
    date_calcul      TEXT NOT NULL,
    UNIQUE (appel_id, chercheur_id)
);

CREATE TABLE IF NOT EXISTS statistiques_appels (
    id           INTEGER PRIMARY KEY,
    appel_id     INTEGER NOT NULL REFERENCES appels(id) ON DELETE CASCADE,
    modele       TEXT NOT NULL,
    nb_matchs    INTEGER NOT NULL DEFAULT 0,
    score_moyen  REAL,
    score_max    REAL,
    age_jours    INTEGER,
    decision     TEXT NOT NULL DEFAULT 'garder'
                 CHECK (decision IN ('garder', 'supprimer')),
    date_calcul  TEXT NOT NULL,
    UNIQUE (appel_id, modele)
);

CREATE TABLE IF NOT EXISTS statistiques_chercheurs (
    id            INTEGER PRIMARY KEY,
    chercheur_id  INTEGER NOT NULL REFERENCES chercheurs(id) ON DELETE CASCADE,
    modele        TEXT NOT NULL,
    nb_matchs     INTEGER NOT NULL DEFAULT 0,
    score_moyen   REAL,
    score_max     REAL,
    age_jours     INTEGER,
    decision      TEXT NOT NULL DEFAULT 'garder'
                  CHECK (decision IN ('garder', 'supprimer')),
    date_calcul   TEXT NOT NULL,
    UNIQUE (chercheur_id, modele)
);

-- Statistiques du scraping : une ligne par source et par execution
CREATE TABLE IF NOT EXISTS stats_scraping (
    id        INTEGER PRIMARY KEY,
    date_run  TEXT NOT NULL,                      -- date et heure de l'execution
    source    TEXT NOT NULL,                      -- anr, horizon, bpifrance, aggregator, region_idf
    trouves   INTEGER,                            -- appels lus sur le site
    gardes    INTEGER,                            -- appels gardes (ouverts ou a venir)
    erreur    TEXT                                -- NULL si tout va bien
);

-- 5. Newsletter 
CREATE TABLE IF NOT EXISTS newsletters (
    id             INTEGER PRIMARY KEY,
    date_creation  TEXT NOT NULL,
    contenu        TEXT,
    statut         TEXT NOT NULL DEFAULT 'brouillon'
                   CHECK (statut IN ('brouillon', 'valide', 'envoye')),
    date_envoi     TEXT
);

-- 6. Logs de monitoring
CREATE TABLE IF NOT EXISTS logs (
    id         INTEGER PRIMARY KEY,
    date       TEXT NOT NULL,
    etape      TEXT NOT NULL,                     -- scraping, embeddings, matching, newsletter
    niveau     TEXT NOT NULL,                     -- INFO, WARNING, ERROR
    source     TEXT,
    message    TEXT
);

CREATE INDEX IF NOT EXISTS idx_appels_cloture ON appels(date_cloture);
CREATE INDEX IF NOT EXISTS idx_matchs_score   ON matchs(score);
CREATE INDEX IF NOT EXISTS idx_appels_etat    ON appels(etat);
"""

# Which kind of call each source gives (column type_appel: national, regional, europeen, international).
# The aggregator mixes all kinds of funders, so we leave it empty there.
TYPE_BY_SOURCE = {
    "anr": "national",
    "bpifrance": "national",
    "horizon": "europeen",
    "region_idf": "regional",
}


def init_db(path="aap.db"):
    """Open (or create) the database file and create the tables that are missing."""
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def record_to_appel(record):
    """Turn one scraper row (columns of utils/storage.py) into the columns of the table appels."""
    collected = record.get("collected_at") or date.today().isoformat()
    return {
        "url": record.get("url") or "",
        "source": record.get("source") or None,
        "financeur": record.get("funder") or None,
        "type_appel": TYPE_BY_SOURCE.get(record.get("source")),
        "titre": record.get("title") or "",
        # the full text of the page is more useful for the NLP than the short summary
        "description": record.get("page_text") or record.get("summary") or None,
        "date_ouverture": record.get("opening_date") or None,
        "date_cloture": record.get("deadline") or None,
        "etat": record.get("state") or None,
        "source_id": record.get("source_id") or None,
        "texte_pdf": record.get("pdf_text_files") or None,
        "date_scraping": collected[:10],
    }


def sauver_appels(conn, records):
    """
    Insert the new calls, update the ones we already have (same url).
    criteres_eligibilite is left to the NLP step: the scraper never overwrites it.
    Returns how many rows were saved and how many were skipped (no url or no title).
    """
    saved = 0
    skipped = 0
    for record in records:
        appel = record_to_appel(record)
        if not appel["url"] or not appel["titre"]:
            skipped += 1
            continue
        conn.execute("""
            INSERT INTO appels (url, source, financeur, type_appel, titre, description,
                                date_ouverture, date_cloture, etat, source_id, texte_pdf,
                                date_scraping)
            VALUES (:url, :source, :financeur, :type_appel, :titre, :description,
                    :date_ouverture, :date_cloture, :etat, :source_id, :texte_pdf,
                    :date_scraping)
            ON CONFLICT(url) DO UPDATE SET
                source = excluded.source,
                financeur = excluded.financeur,
                type_appel = excluded.type_appel,
                titre = excluded.titre,
                description = excluded.description,
                date_ouverture = excluded.date_ouverture,
                date_cloture = excluded.date_cloture,
                etat = excluded.etat,
                source_id = excluded.source_id,
                texte_pdf = excluded.texte_pdf,
                date_maj = excluded.date_scraping
        """, appel)
        saved += 1
    conn.commit()
    if skipped:
        log.warning("%d calls not saved in appels (no url or no title)", skipped)
    return {"saved": saved, "skipped": skipped}


def sauver_stats(conn, source, stats, date_run):
    """Save the numbers of one source for this run (stats come from main.run_source)."""
    conn.execute("""
        INSERT INTO stats_scraping (date_run, source, trouves, gardes, erreur)
        VALUES (?, ?, ?, ?, ?)
    """, (date_run, source, stats.get("fetched"), stats.get("kept"), stats.get("error")))
    conn.commit()
