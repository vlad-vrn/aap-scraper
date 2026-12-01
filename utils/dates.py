"""
Find the opening date and the deadline of a call in free text (web page, description).

Used when a source does not give the dates in a structured field:
  - appelsprojetsrecherche.fr: some calls have no date in the CSV, but the description or the
    funder's own page says "Date limite de soumission : 8 décembre 2026 à 16:00",
  - ANR: a call page without the usual calendar,
  - Région Île-de-France: aids without a closing date.

Rules (conservative: a wrong deadline is worse than an empty one):
  - a date counts as a deadline only on a line that contains a deadline word
    ("date limite", "clôture", "jusqu'au", "deadline"...), a date counts as an opening date
    only on a line with "ouverture" / "ouvert",
  - "du 7 janvier au 22 mars 2026" gives both dates,
  - the FIRST deadline in the text is kept: for calls in several steps (pre-proposals, then
    full proposals) the first one is the last day a new team can apply,
  - month-only dates ("Février 2027") are not exact: they are read by month_of() only.
"""
import re

MONTHS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "décembre": 12, "decembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    # short forms used by appelsprojetsrecherche.fr: "8 déc. 2026", "12 janv. 2027"
    "janv": 1, "févr": 2, "fevr": 2, "avr": 4, "juil": 7, "sept": 9, "oct": 10, "nov": 11,
    "déc": 12, "dec": 12,
}
# Longest names first, and never inside a longer word ("nov" must not match "novateur")
MONTH_NAMES = "(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")(?![a-zéû])\.?"

# 8 décembre 2026 / 1er octobre 2025 / 8 déc. 2026 / 15/02/2027 / 15.02.2027 / 2027-02-15
DATE_PATTERN = re.compile(
    r"(?P<day>\d{1,2})(?:er)?\s+(?P<month>" + MONTH_NAMES + r")\s+(?P<year>\d{4})"
    r"|(?P<d2>\d{1,2})[/.](?P<m2>\d{1,2})[/.](?P<y2>\d{4})"
    r"|(?P<y3>\d{4})-(?P<m3>\d{2})-(?P<d3>\d{2})",
    re.IGNORECASE)
# du 7 janvier au 22 mars 2026 (the first date may have no year)
RANGE_PATTERN = re.compile(
    r"\bdu\s+(?P<day>\d{1,2})(?:er)?\s+(?P<month>" + MONTH_NAMES + r")(?:\s+(?P<year>\d{4}))?"
    r"\s+au\s+(?P<end>\d{1,2}(?:er)?\s+(?:" + MONTH_NAMES + r")\s+\d{4})",
    re.IGNORECASE)
MONTH_ONLY_PATTERN = re.compile(r"(?P<month>" + MONTH_NAMES + r")\s+(?P<year>\d{4})", re.IGNORECASE)

DEADLINE_WORDS = ["date limite", "limite de dépôt", "limite de depot", "limite de soumission",
                  "clôture", "cloture", "fermeture", "jusqu'au", "jusqu’au", "deadline",
                  "date de fin", "fin de dépôt", "avant le", "au plus tard"]
OPENING_WORDS = ["ouverture", "ouvert le", "ouvert du", "ouverts du", "date de début", "opening"]


def month_number(name):
    """'Décembre' / 'déc.' -> 12."""
    return MONTHS[name.lower().rstrip(".")]


def iso(year, month, day):
    """Return 'YYYY-MM-DD', or '' if the date does not exist (e.g. 31/02)."""
    year, month, day = int(year), int(month), int(day)
    if not (1 <= month <= 12 and 1 <= day <= 31 and 2000 <= year <= 2100):
        return ""
    return "%04d-%02d-%02d" % (year, month, day)


def first_date(text):
    """The first exact date of a text as 'YYYY-MM-DD' ('' if there is none)."""
    for match in DATE_PATTERN.finditer(text):
        if match.group("day"):
            value = iso(match.group("year"), month_number(match.group("month")), match.group("day"))
        elif match.group("d2"):
            value = iso(match.group("y2"), match.group("m2"), match.group("d2"))
        else:
            value = iso(match.group("y3"), match.group("m3"), match.group("d3"))
        if value:
            return value
    return ""


def month_of(text):
    """For month-only dates ('Février 2027', 'mi janvier 2027'): return 'YYYY-MM' ('' if none)."""
    match = MONTH_ONLY_PATTERN.search(text)
    if match is None:
        return ""
    return "%s-%02d" % (match.group("year"), month_number(match.group("month")))


def contains(line, words):
    lower = line.lower()
    return any(word in lower for word in words)


def position_of(line, words):
    """Position of the first of these words in the line (-1 if none is there)."""
    lower = line.lower()
    positions = [lower.find(word) for word in words if word in lower]
    return min(positions) if positions else -1


def split_lines(text):
    """Cut a text into short pieces: lines, then sentences (descriptions are one long line).
    A sentence ends with . ; ! ? followed by a capital letter, so "8 déc. 2026" stays whole."""
    pieces = []
    for line in text.splitlines():
        for sentence in re.split(r"(?<=[.;!?])\s+(?=[A-ZÀ-ÖØ-Ý«\"])", line):
            if sentence.strip():
                pieces.append(sentence.strip())
    return pieces


def find_dates(text):
    """Return (opening_date, deadline) found in a free text, as 'YYYY-MM-DD' ('' when not found)."""
    opening = ""
    deadline = ""
    for line in split_lines(text):
        date_range = RANGE_PATTERN.search(line)
        if date_range and not deadline:
            end = first_date(date_range.group("end"))
            year = date_range.group("year") or end[:4]
            start = iso(year, month_number(date_range.group("month")), date_range.group("day")) if end else ""
            if end:
                deadline = end
                opening = opening or start
            continue
        # The date that belongs to a word is the first date AFTER it:
        # "Ouverture : 15 oct. 2026 Clôture : 12 janv. 2027" -> opening 15/10, deadline 12/01
        deadline_at = position_of(line, DEADLINE_WORDS)
        opening_at = position_of(line, OPENING_WORDS)
        if not deadline and deadline_at >= 0:
            deadline = first_date(line[deadline_at:])
        if not opening and opening_at >= 0:
            end = deadline_at if deadline_at > opening_at else len(line)
            opening = first_date(line[opening_at:end])
    return opening, deadline
