"""
Shared utilities used across all scrapers:
  - HTTP session with polite rate limiting
  - Retry logic for flaky responses
  - Logging setup
"""

import time
import logging
import requests
from fake_useragent import UserAgent

# ── Logging ────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


def make_session() -> requests.Session:
    """
    Returns an HTTP Session with a rotating User-Agent header.

    WHY a Session?  It reuses the underlying TCP connection across requests,
    which is faster AND looks more like a real browser than firing a fresh
    connection every time.

    WHY a fake User-Agent?  Some sites return empty tables or 403 errors if
    the request looks like a bot.  Rotating the UA string helps us look like
    a normal browser visit.
    """
    ua = UserAgent()
    session = requests.Session()
    session.headers.update({
        "User-Agent": ua.random,
        "Accept-Language": "en-US,en;q=0.9",
    })
    return session


def polite_get(session: requests.Session, url: str, delay: float, retries: int = 3) -> requests.Response:
    """
    GET a URL with:
      1. A sleep BEFORE the request (rate limiting)
      2. Automatic retry on 429 (Too Many Requests) or 5xx errors

    Parameters
    ----------
    session : the shared requests.Session
    url     : the URL to fetch
    delay   : seconds to wait before each request
    retries : how many times to retry on failure

    Returns
    -------
    A requests.Response object (caller checks .status_code / .text)
    """
    time.sleep(delay)  # always wait before hitting the server

    for attempt in range(1, retries + 1):
        try:
            response = session.get(url, timeout=15)

            if response.status_code == 429:
                wait = 60 * attempt  # back off: 60s, 120s, 180s
                logger.warning(f"Rate-limited on {url}. Waiting {wait}s …")
                time.sleep(wait)
                continue

            if response.status_code >= 500:
                logger.warning(f"Server error {response.status_code} on attempt {attempt} for {url}")
                time.sleep(10 * attempt)
                continue

            response.raise_for_status()
            # Force UTF-8 so accented player names (Pastrňák, Lafrenière, etc.)
            # decode correctly regardless of what the server claims in headers.
            response.encoding = 'utf-8'
            return response

        except requests.RequestException as e:
            logger.error(f"Request failed (attempt {attempt}/{retries}): {e}")
            if attempt == retries:
                raise

    raise RuntimeError(f"All {retries} attempts failed for {url}")
