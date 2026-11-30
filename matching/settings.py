import os

MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODEL_REVISION = "main"

DATA_DIR = os.path.join("data", "matching")
RESEARCHERS_FILE = os.path.join(DATA_DIR, "researchers.json")
EMBEDDINGS_DB = os.path.join(DATA_DIR, "embeddings.db")
CALLS_DIR = os.path.join("data", "output")

USER_AGENT = "PI2-ESILV-matching-AAP/0.1 (projet etudiant)"
FACULTY_URL = "https://www.esilv.fr/recherche/corps-professoral/"
PROFILE_BASE_URL = "https://www.devinci.fr/enseignant-chercheur/"
HAL_API_URL = "https://api.archives-ouvertes.fr/search/"
HAL_MIN_YEAR = 2015
HAL_MAX_ROWS = 100
AFFILIATION_KEYWORD = "vinci"
KEYWORDS_PER_RESEARCHER = 10

ABSTRACT_WORDS = 80
CHUNK_WORDS = 100
MAX_CHUNKS_PER_CALL = 20

TOP_K = 3
THRESHOLD = 0.40
CATEGORY_COLUMN = "funder"
MAX_EMBEDDING_AGE_DAYS = 180
