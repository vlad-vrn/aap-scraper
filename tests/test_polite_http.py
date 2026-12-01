"""robots.txt, delays, blocks: the rules that keep the scraper polite."""
from urllib import robotparser

import pytest

import config
from utils import http_client
from utils.robots import RobotsRules
from conftest import read

UA = config.USER_AGENT


def test_robots_rules_for_anr():
    rules = RobotsRules(read("anr_robots.txt"))
    assert not rules.can_fetch(UA, "https://anr.fr/rss/?aap")
    assert not rules.can_fetch(UA, "https://anr.fr/fr/appels/?q=sante")
    assert rules.can_fetch(UA, "https://anr.fr/fr/appels/")
    assert rules.can_fetch(UA, "https://anr.fr/fr/detail/call/2019?no_cache=1")
    assert rules.can_fetch(UA, "https://anr.fr/fileadmin/aap/2026/france2030-aap-labex-2030-2026.pdf")


def test_python_robotparser_misses_the_anr_rss_rule():
    """Why utils/robots.py exists: the built-in parser stops at blank lines and allows /rss/."""
    parser = robotparser.RobotFileParser()
    parser.parse(read("anr_robots.txt").splitlines())
    assert parser.can_fetch(UA, "https://anr.fr/rss/?aap")              # wrong answer
    assert not RobotsRules(read("anr_robots.txt")).can_fetch(UA, "https://anr.fr/rss/?aap")


def test_robots_rules_for_idf_and_bpifrance():
    idf = RobotsRules(read("idf_robots.txt"))
    assert not idf.can_fetch(UA, "https://data.iledefrance.fr/api/explore/v2.1/catalog/datasets/"
                                 "aides-appels-a-projets/exports/json")
    assert idf.can_fetch(UA, "https://data.iledefrance.fr/explore/dataset/aides-appels-a-projets/information/")
    assert not idf.can_fetch(UA, "https://data.iledefrance.fr/explore/dataset/x/download")   # wildcard rule
    bpi = RobotsRules(read("bpifrance_robots.txt"))
    assert bpi.can_fetch(UA, "https://www.bpifrance.fr/nos-appels-a-projets-concours?page=2")
    assert not bpi.can_fetch(UA, "https://www.bpifrance.fr/recherche/")


def test_user_agent_uses_the_standard_robot_format():
    assert UA.startswith("Mozilla/5.0 (compatible; ESILV-PI2-AAP-Scraper/")


class FakeResponse:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text


@pytest.fixture
def fake_site(monkeypatch):
    """A fake website: robots.txt from a fixture, a fixed HTTP status for every other URL."""
    site = {"robots_status": 200, "robots": "User-agent: *\nDisallow:\n", "status": 200, "calls": []}

    def fake_get(url, **kwargs):
        site["calls"].append(url)
        return FakeResponse(site["robots_status"], site["robots"])

    def fake_request(method, url, **kwargs):
        site["calls"].append(url)
        return FakeResponse(site["status"], "ok")

    monkeypatch.setattr(http_client.session, "get", fake_get)
    monkeypatch.setattr(http_client.session, "request", fake_request)
    monkeypatch.setattr(config, "REQUEST_DELAY_SECONDS", 0)
    monkeypatch.setattr(http_client.time, "sleep", lambda seconds: None)
    return site


def test_forbidden_url_needs_an_explicit_reason(fake_site):
    fake_site["robots"] = read("anr_robots.txt")
    assert http_client.get("https://anr.fr/rss/?aap") is None                      # skipped
    assert http_client.get("https://anr.fr/rss/?aap", robots_override="tutor approved").text == "ok"


def test_403_stops_immediately_without_retry(fake_site):
    fake_site["status"] = 403
    with pytest.raises(http_client.Blocked):
        http_client.get("https://www.bpifrance.fr/nos-appels-a-projets-concours")
    assert sum("nos-appels" in url for url in fake_site["calls"]) == 1


def test_429_also_stops(fake_site):
    fake_site["status"] = 429
    with pytest.raises(http_client.Blocked):
        http_client.get("https://example.org/page")


def test_server_errors_are_retried_then_give_none(fake_site):
    fake_site["status"] = 503
    assert http_client.get("https://example.org/page") is None
    assert sum(url.endswith("/page") for url in fake_site["calls"]) == config.MAX_RETRIES + 1


def test_no_robots_file_means_allowed(fake_site):
    fake_site["robots_status"] = 404
    assert http_client.is_allowed_by_robots("https://example.org/anything")


def test_robots_server_error_means_forbidden(fake_site):
    fake_site["robots_status"] = 500
    assert not http_client.is_allowed_by_robots("https://example.org/anything")
