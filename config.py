# Global settings of the scraper.
# Change the values here rather than inside the code.
import os

# Name sent to the websites. Standard robot format "Mozilla/5.0 (compatible; Name/version; ...)",
# the one Googlebot uses: it clearly says we are a robot. Bpifrance's firewall answers 403 to other
# formats (tested on 26/11/2026). Put a real team contact email in the AAP_CONTACT_EMAIL environment
# variable: site admins can then reach us instead of blocking us.
CONTACT_EMAIL = os.environ.get("AAP_CONTACT_EMAIL", "")
USER_AGENT = ("Mozilla/5.0 (compatible; ESILV-PI2-AAP-Scraper/0.2; projet etudiant ESILV"
              + ("; contact: " + CONTACT_EMAIL if CONTACT_EMAIL else "") + ")")

# Politeness: minimum pause between two requests to the same site, and max waiting time per request
REQUEST_DELAY_SECONDS = 1.5
BPIFRANCE_DELAY_SECONDS = 5.0   # Bpifrance blocks bots (CloudFront 403): stay slow and light
REQUEST_TIMEOUT_SECONDS = 30
MAX_RETRIES = 2                 # only for network errors and HTTP 5xx, never for 403/429

# Where files are written
OUTPUT_DIR = "data/output"   # CSV files
PDF_DIR = "data/pdfs"        # downloaded PDFs + their extracted text (.txt)
LOG_DIR = "logs"             # one log file per run
DB_PATH = os.environ.get("AAP_DB_PATH", "data/calls.db")   # SQLite database (calls + run statistics)
AAP_DB_PATH = os.environ.get("AAP_TEAM_DB_PATH", "data/aap.db")  # team database (utils/aap_db.py): appels + stats_scraping

# PDFs: how many PDFs to download per call (the main call text is put first, annexes after)
MAX_PDFS_PER_CALL = 3
# Long PDFs (some ANR documents have 150+ pages): limits so memory and time stay reasonable
MAX_PDF_MB = 25
MAX_PDF_PAGES = 80
MAX_TEXT_CHARS = 200_000

# OCR is only used when a PDF has almost no text layer (= scanned document)
OCR_MIN_CHARS_PER_PAGE = 100
OCR_LANGUAGES = "fra+eng"
OCR_MAX_PAGES = 15           # OCR is slow: only the first pages

# Undated calls published longer ago than this are considered stale (appelsprojetsrecherche.fr)
STALE_AFTER_DAYS = 365
# appelsprojetsrecherche.fr: ~1/4 of the calls have no date in the CSV export. Look for the exact
# dates in the description, then on the portal's call page, then on the funder's page
# (about 1 to 2 extra requests per undated call).
AGGREGATOR_FIND_MISSING_DATES = True

# ANR: robots.txt says "Disallow: /rss/", but ANR's own website invites people to subscribe to the
# feed, and the tutor decided on 24/11/2026 to use the RSS feed. Each run logs this exception.
ANR_RSS_APPROVED = True

# Bpifrance: the listing cards already give title, dates and summary. Opening every call page
# (and its PDFs) multiplies the requests on a site that blocks bots, so it is off by default.
BPIFRANCE_OPEN_CALL_PAGES = False

# Région Île-de-France: robots.txt of data.iledefrance.fr says "Disallow: /api/" for all robots,
# and the region website forbids every URL containing "recherche". The open data API is the only
# usable route, so the source stays OFF until the tutor approves it: set AAP_IDF_API_APPROVED=1.
IDF_API_APPROVED = os.environ.get("AAP_IDF_API_APPROVED") == "1"
# Only ~31 of the ~357 regional aids concern research or higher education.
IDF_RESEARCH_ONLY = True
