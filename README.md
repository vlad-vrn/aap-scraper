# Prototype de collecte d'appels à projets (PI2 n°158)

## Installation
```bash
python -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -r requirements.txt
```
Pour l'OCR des PDF scannés (indispensable pour les textes France 2030 de l'ANR), installer aussi
Tesseract (langues fra + eng) et Poppler, par exemple sous Arch :
`pacman -S tesseract tesseract-data-fra tesseract-data-eng poppler`.

Avant de lancer chaque semaine : mettre un vrai email de contact d'équipe dans la variable
d'environnement `AAP_CONTACT_EMAIL` (il est ajouté au User-Agent, voir `config.py`).

## Documentation
`docs/documentation_code.tex` (et le PDF compilé) explique le code problème par problème :
le problème, la solution retenue, puis l'implémentation.
Compilation : `cd docs && pdflatex documentation_code.tex && pdflatex documentation_code.tex`.

## Lancer
```bash
python main.py --max-items 5 --no-pdf     # test rapide
python main.py --max-items 5              # avec les PDF
python main.py                            # tout
python main.py --no-db                    # CSV seulement, sans base SQLite
python -m scrapers.anr                    # tester une seule source
python -m scrapers.region_idf --columns   # voir les colonnes du jeu de données Région
python -m pytest                          # 32 tests hors ligne (vraies pages enregistrées le 23/11/2026)
```
Sorties : `data/output/aap_<date>.csv`, base SQLite `data/calls.db`, PDF et textes extraits dans
`data/pdfs/<source>/`, logs dans `logs/`.

## Sources et règles (robots.txt)
| Source | Méthode | Filtre |
|---|---|---|
| Horizon Europe | API Funding & Tenders (SEDIA) | dates réelles (l'API garde des sujets clos marqués « open ») |
| appelsprojetsrecherche.fr | export CSV officiel (`/export-csv`, ~24 financeurs) | non clos ; sans date gardés sauf si publiés il y a > 1 an |
| ANR | flux RSS officiel `anr.fr/rss/?aap` → page de chaque appel → PDF | non clos |
| Bpifrance | pages de liste HTML seulement, 5 s entre les pages | non clos |
| Région Île-de-France | open data (JSON) | thèmes recherche exacts, non clos — **désactivé** (voir ci-dessous) |

- robots.txt est vérifié avant **chaque** requête (`utils/robots.py`, conforme RFC 9309 : le module
  Python `urllib.robotparser` s'arrête aux lignes vides et ignore donc la plupart des règles d'anr.fr).
- Une URL interdite n'est demandée que si l'équipe l'a décidé (`robots_override="raison"`), et la raison
  est écrite dans le log à chaque fois :
  - **ANR RSS** : robots.txt dit `Disallow: /rss/`, mais l'ANR invite à s'abonner au flux ; décision du
    tuteur le 24/11/2026 (`ANR_RSS_APPROVED`).
  - **Île-de-France** : `data.iledefrance.fr` dit `Disallow: /api/` et le site de la Région interdit les
    URL contenant « recherche ». Source **désactivée** jusqu'à l'accord du tuteur :
    `AAP_IDF_API_APPROVED=1`. La copie data.gouv.fr renvoie vers la même adresse `/api/`.
- HTTP 403 / 429 = on arrête la source tout de suite (pas de nouvel essai). Une source en échec
  n'arrête jamais les autres.
- User-Agent au format standard des robots `Mozilla/5.0 (compatible; ESILV-PI2-AAP-Scraper/0.2; …)` :
  le pare-feu de Bpifrance refuse les autres formats.

## Dates limites (deadline)
| Source | Où on lit la date exacte |
|---|---|
| Horizon Europe | API (`deadlineDate`). Sujets en deux étapes (`two-stage`) : date de l'étape 1 (dernier jour pour une nouvelle équipe) ; sujets à plusieurs cut-offs (EIC, ERC PoC) : prochaine date |
| appelsprojetsrecherche.fr | export CSV ; s'il n'y a pas de date (~1/4 des appels) : description, puis page de l'appel sur le portail (« Clôture : 8 déc. 2026 »), puis page du financeur |
| ANR | calendrier de la page de l'appel (`data-date`) : « Fermeture », « Clôture » ou « Limite de dépôt des pré-propositions » (première étape gardée) |
| Bpifrance | carte de la page de liste (« 01/10/2026 au 01/12/2026 ») |
| Région Île-de-France | `date_cloture` ; sinon le texte de l'aide (beaucoup d'aides sont permanentes) |

Une date écrite en texte n'est retenue que sur une ligne avec un mot de date limite (`utils/dates.py`).
Les pré-annonces ANR n'ont que des mois (« Février 2027 ») : pas de date inventée, mais `state = upcoming`.
`dates_text` garde toutes les étapes et indique d'où vient la date (« deadline from: portal page »).

## Base de données (SQLite, `data/calls.db`)
- `calls` : une ligne par appel, mêmes colonnes que le CSV, unique sur `(source, source_id)` ;
  `state` = open / upcoming / unknown (calculé à partir des dates, mêmes mots pour toutes les sources) ;
  `content_hash`, `first_seen`, `last_seen` pour suivre les changements d'une semaine à l'autre.
- `runs` : une ligne par lancement (ok / partial / failed).
- `run_stats` : par lancement et par source : lus, gardés, nouveaux, modifiés, inchangés, requêtes,
  durée, erreur.

## PDF longs
Téléchargement en flux limité à 25 Mo, lecture page par page limitée à 80 pages et 200 000 caractères,
texte principal de l'appel lu en premier (annexes, règlements, FAQ après). PDF scannés sans OCR
installé : `pdf_methods = needs_ocr`.

## Structure
```
main.py                   lance les scrapers, écrit le CSV et la base SQLite, affiche les statistiques
config.py                 paramètres (délais, dossiers, PDF, OCR, sources activées)
scrapers/
  anr.py                  flux RSS anr.fr + pages de chaque appel + PDF
  bpifrance.py            HTML : pages de liste bpifrance.fr/nos-appels-a-projets-concours
  horizon.py              API Funding & Tenders (SEDIA)
  region_idf.py           open data data.iledefrance.fr (JSON) + PDF des aides (désactivé)
  aggregator.py           export CSV appelsprojetsrecherche.fr
  common.py               lecture d'une page d'appel (texte, lignes de dates, PDF)
utils/
  http_client.py          requêtes, délai par site, robots.txt, arrêt sur 403/429, compteur
  robots.py               lecture de robots.txt conforme au standard (RFC 9309)
  html_tools.py           texte principal d'une page, liens PDF, lignes de dates
  pdf_tools.py            téléchargement PDF (limité), texte (pdfplumber) puis OCR si scanné
  storage.py              format commun d'une ligne (COLUMNS), état des dates, CSV
  database.py             SQLite : calls, runs, run_stats
  report.py               tableau de taux de remplissage par source
tests/                    tests hors ligne + vraies pages enregistrées (fixtures)
extraction/
  field_extractor.py      étape suivante : extraction des champs par modèle QA (BERT)
```

## Ajouter une source
Créer `scrapers/<nom>.py` avec une fonction `scrape(max_items=None, with_pdfs=True)` qui renvoie
une liste de lignes créées avec `new_record()`, puis l'ajouter dans `scrapers/__init__.py`.
Pour les statistiques, le module peut aussi remplir `last_fetched` (nombre d'appels lus) et
`last_error` (ex. « Blocked: … »), lus par `main.py`.
