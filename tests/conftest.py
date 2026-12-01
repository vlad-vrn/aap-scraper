"""
Shared test setup. The tests run OFFLINE on real pages saved on 23/11/2026 (tests/fixtures):
no request is sent to any website. "Today" is fixed to that day, so the results never change.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))   # so that "import config", "from scrapers import ..." work

FIXTURES = Path(__file__).parent / "fixtures"
CAPTURE_DAY = "2026-11-23"      # day the fixtures were downloaded


def read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    """Every module that compares dates with today sees 23/11/2026."""
    from utils import storage
    from scrapers import aggregator, horizon, region_idf
    for module in (storage, aggregator, horizon, region_idf):
        monkeypatch.setattr(module, "today_iso", lambda: CAPTURE_DAY)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Safety net: a test that tries to reach a real website fails immediately."""
    from utils import http_client

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(http_client.session, "request", refuse)
    monkeypatch.setattr(http_client.session, "get", refuse)
    monkeypatch.setattr(http_client, "robots_cache", {})
    monkeypatch.setattr(http_client, "last_request_time", {})
