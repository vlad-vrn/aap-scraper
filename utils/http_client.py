"""
All the network requests of the project go through this file.
It takes care of these things so the scrapers don't have to:
  - waiting between two requests to the same site (we don't want to overload the sites),
  - checking robots.txt before EVERY request (HTML pages, APIs, files),
  - stopping a source as soon as a site refuses us (HTTP 403 / 429): we never insist,
  - retrying only on network errors and server errors (HTTP 5xx),
  - catching other errors (a failed request returns None instead of crashing),
  - counting the requests, for the run statistics.

When robots.txt forbids a URL that the team decided to use anyway (e.g. the ANR RSS feed,
approved by the tutor), the scraper passes robots_override="<reason>": the request is made
and the reason is written in the log, so every exception stays visible.
"""
import time
import logging
from urllib.parse import urlsplit

import requests

import config
from utils.robots import RobotsRules

log = logging.getLogger(__name__)


class Blocked(Exception):
    """The site refused us (HTTP 403 or 429). The scraper must stop this source, not retry."""


# One shared session = faster (connections are reused) and same User-Agent everywhere
session = requests.Session()
session.headers.update({"User-Agent": config.USER_AGENT, "Accept-Language": "fr,en;q=0.8"})

robots_cache = {}       # site -> RobotsRules (robots.txt downloaded only once per site)
last_request_time = {}  # site -> time of the last request, used to space out the requests
request_count = 0       # number of requests made, read by main.py for the statistics


def site_of(url):
    parts = urlsplit(url)
    return parts.scheme + "://" + parts.netloc


def load_robots(site):
    """Download and parse the robots.txt of a website, following RFC 9309:
    no file (4xx) = everything allowed; server error (5xx) or unreachable = everything forbidden."""
    global request_count
    try:
        response = session.get(site + "/robots.txt", timeout=config.REQUEST_TIMEOUT_SECONDS)
        request_count += 1
    except requests.RequestException as error:
        log.warning("Could not read robots.txt of %s (%s): assuming everything is forbidden", site, error)
        return RobotsRules(disallow_all=True)
    if response.status_code >= 500:
        return RobotsRules(disallow_all=True)
    if response.status_code >= 400:
        return RobotsRules(allow_all=True)
    return RobotsRules(response.text)


def is_allowed_by_robots(url):
    """Check the site's robots.txt to know if our bot is allowed to read this URL."""
    site = site_of(url)
    if site not in robots_cache:
        robots_cache[site] = load_robots(site)
    return robots_cache[site].can_fetch(config.USER_AGENT, url)


def wait_politely(url, delay=None):
    """Sleep a little so that two requests to the same site are never closer than the delay."""
    if delay is None:
        delay = config.REQUEST_DELAY_SECONDS
    site = site_of(url)
    elapsed = time.time() - last_request_time.get(site, 0)
    if elapsed < delay:
        time.sleep(delay - elapsed)
    last_request_time[site] = time.time()


def request(method, url, robots_override=None, delay=None, **kwargs):
    """Make one request. Returns the response (HTTP 200), or None if anything went wrong.
    Raises Blocked on HTTP 403 / 429 so that the scraper stops this source."""
    global request_count
    if not is_allowed_by_robots(url):
        if not robots_override:
            log.warning("robots.txt forbids this URL, skipped: %s", url)
            return None
        log.warning("robots.txt forbids %s, fetched anyway because: %s", url, robots_override)
    kwargs.setdefault("timeout", config.REQUEST_TIMEOUT_SECONDS)

    for attempt in range(config.MAX_RETRIES + 1):
        wait_politely(url, delay)
        try:
            response = session.request(method, url, **kwargs)
            request_count += 1
        except requests.RequestException as error:
            log.warning("Request failed for %s: %s (attempt %d)", url, error, attempt + 1)
            time.sleep(2 ** attempt)
            continue
        if response.status_code in (403, 429):
            raise Blocked("HTTP %d for %s" % (response.status_code, url))
        if response.status_code >= 500:
            log.warning("HTTP %s for %s (attempt %d)", response.status_code, url, attempt + 1)
            time.sleep(2 ** attempt)
            continue
        if response.status_code != 200:
            log.warning("HTTP %s for %s", response.status_code, url)
            return None
        return response
    return None


def get(url, params=None, robots_override=None, delay=None, **kwargs):
    """Download a URL with a GET request. Returns the response, or None if anything went wrong."""
    return request("GET", url, robots_override=robots_override, delay=delay, params=params, **kwargs)


def post(url, params=None, files=None, robots_override=None):
    """Send a POST request to an API (the EU search API needs POST). Returns the response or None."""
    return request("POST", url, robots_override=robots_override, params=params, files=files)
