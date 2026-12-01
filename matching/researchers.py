import os
import re
import json
import hashlib
import logging
import argparse
import unicodedata
from collections import Counter

import requests

import config
from utils import http_client, html_tools
from matching import settings

log = logging.getLogger(__name__)

PROFILE_LINK = re.compile(r"devinci\.fr/enseignant-chercheur/([^/?#]+)")
DEPARTMENTS = ["Informatique", "Mathématiques", "Mathematiques", "Finance", "Mécanique",
               "Sciences de l'Ingénieur", "Sciences de l'ingénieur", "Management"]
HEADINGS = ["h2", "h3", "h4", "h5"]


def fetch(url, params=None, check_robots=True):
    if check_robots and not http_client.is_allowed_by_robots(url):
        log.warning("robots.txt forbids this URL, skipped: %s", url)
        return None
    http_client.wait_politely()
    try:
        response = requests.get(url, params=params, headers={"User-Agent": settings.USER_AGENT},
                                timeout=config.REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as error:
        log.warning("Request failed for %s: %s", url, error)
        return None
    if response.status_code != 200:
        log.warning("HTTP %s for %s", response.status_code, url)
        return None
    return response


def strip_accents(text):
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def name_from_slug(slug):
    return " ".join(part.capitalize() for part in slug.split("-"))


def find_member_block(link):
    block = link
    for _ in range(8):
        if block.parent is None:
            break
        block = block.parent
        heading = block.find(HEADINGS)
        if heading is not None:
            return block, heading
    return block, None


def find_department(text):
    for department in DEPARTMENTS:
        if department in text:
            return department
    return ""


def parse_faculty_page(html):
    soup = html_tools.parse_html(html)
    seen = set()
    members = []
    for link in soup.find_all("a", href=True):
        match = PROFILE_LINK.search(link["href"])
        if match is None or match.group(1) in seen:
            continue
        slug = match.group(1)
        seen.add(slug)
        block, heading = find_member_block(link)
        if heading is not None:
            name = heading.get_text(" ", strip=True)
        else:
            name = name_from_slug(slug)
        members.append({
            "id": slug,
            "name": name,
            "department": find_department(block.get_text(" ", strip=True)),
            "profile_url": settings.PROFILE_BASE_URL + slug + "/",
        })
    return members


def hal_parameters(name):
    return {
        "q": 'authFullName_s:"' + name + '"',
        "fq": "producedDateY_i:[" + str(settings.HAL_MIN_YEAR) + " TO *]",
        "fl": "title_s,abstract_s,keyword_s,producedDateY_i,structName_s,uri_s",
        "rows": settings.HAL_MAX_ROWS,
        "sort": "producedDateY_i desc",
        "wt": "json",
    }


def first_item(values):
    if not values:
        return ""
    return str(values[0])


def is_affiliated(publication):
    for structure in publication["structures"]:
        if settings.AFFILIATION_KEYWORD in strip_accents(structure):
            return True
    return False


def fetch_publications(name):
    response = fetch(settings.HAL_API_URL, params=hal_parameters(name), check_robots=False)
    if response is None:
        return [], False
    try:
        documents = response.json().get("response", {}).get("docs", [])
    except ValueError:
        log.warning("HAL: invalid JSON for %s", name)
        return [], False

    publications = []
    for document in documents:
        publications.append({
            "title": first_item(document.get("title_s")),
            "abstract": first_item(document.get("abstract_s")),
            "keywords": document.get("keyword_s", []),
            "year": document.get("producedDateY_i"),
            "url": document.get("uri_s", ""),
            "structures": document.get("structName_s", []),
        })

    affiliated = [publication for publication in publications if is_affiliated(publication)]
    if affiliated:
        return affiliated, True
    return publications, False


def top_keywords(publications):
    counter = Counter()
    for publication in publications:
        for keyword in publication["keywords"]:
            cleaned = keyword.strip().lower()
            if cleaned:
                counter[cleaned] += 1
    return [keyword for keyword, _ in counter.most_common(settings.KEYWORDS_PER_RESEARCHER)]


def collect_researchers(max_researchers=None):
    response = fetch(settings.FACULTY_URL)
    if response is None:
        log.error("Could not read the faculty page %s", settings.FACULTY_URL)
        return []

    members = parse_faculty_page(response.text)
    log.info("Faculty page: %d researchers with a DVRC profile", len(members))
    if not members:
        log.warning("No profile link found in the faculty page (%d characters received, %d links to devinci.fr). "
                    "Use --researchers-from with an existing researchers file.",
                    len(response.text), response.text.count("devinci.fr"))
    if max_researchers:
        members = members[:max_researchers]

    researchers = []
    for member in members:
        publications, affiliation_checked = fetch_publications(member["name"])
        member["publications"] = publications
        member["keywords"] = top_keywords(publications)
        member["affiliation_checked"] = affiliation_checked
        researchers.append(member)
        warning = ""
        if publications and not affiliation_checked:
            warning = " (no Vinci affiliation found, possible homonym)"
        log.info("%s: %d publications%s", member["name"], len(publications), warning)
    return researchers


def save_researchers(researchers, path=settings.RESEARCHERS_FILE):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(researchers, file, ensure_ascii=False, indent=2)
    log.info("%d researchers saved in %s", len(researchers), path)


def load_researchers(path=settings.RESEARCHERS_FILE):
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def from_french_keys(entry):
    slug = entry.get("url_profil", "").rstrip("/").split("/")[-1] or entry.get("id", "")
    publications = []
    for publication in entry.get("publications", []):
        publications.append({
            "title": publication.get("titre", ""),
            "abstract": publication.get("resume", ""),
            "keywords": publication.get("mots_cles", []),
            "year": publication.get("annee"),
            "url": publication.get("url", ""),
            "structures": publication.get("structures", []),
        })
    return {
        "id": slug,
        "name": entry.get("nom", slug),
        "department": entry.get("departement", ""),
        "profile_url": entry.get("url_profil", ""),
        "publications": publications,
        "keywords": entry.get("mots_cles", []),
        "affiliation_checked": entry.get("affiliation_vinci_verifiee", False),
    }


def import_researchers(path):
    with open(path, encoding="utf-8") as file:
        entries = json.load(file)
    researchers = []
    for entry in entries:
        if "nom" in entry:
            researchers.append(from_french_keys(entry))
        else:
            researchers.append(entry)
    log.info("%d researchers imported from %s", len(researchers), path)
    return researchers


def publication_id(researcher_id, publication):
    key = publication.get("url") or publication.get("title", "")
    return researcher_id + ":" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def publication_text(publication):
    parts = [publication.get("title", "")]
    if publication.get("keywords"):
        parts.append(", ".join(publication["keywords"]))
    abstract_words = publication.get("abstract", "").split()[:settings.ABSTRACT_WORDS]
    if abstract_words:
        parts.append(" ".join(abstract_words))
    return ". ".join(part for part in parts if part)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="Build the DVRC researcher profiles from the ESILV website and HAL.")
    parser.add_argument("--max", type=int, default=None, help="only the first N researchers (test)")
    parser.add_argument("--output", default=settings.RESEARCHERS_FILE)
    arguments = parser.parse_args()
    save_researchers(collect_researchers(arguments.max), arguments.output)
