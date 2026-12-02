"""HTTP GET with retries for rate limits, timeouts and server errors."""
from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "smogready-ingestion/1.0 (university MLOps project)"


class SourceError(RuntimeError):
    """A source could not be reached or returned an unusable answer."""


class BadRequest(SourceError):
    """The source rejected the request (HTTP 400), e.g. an unknown variable."""


def get(url: str, params=None, as_json: bool = True, tries: int = 5, timeout: int = 120):
    last = None
    for attempt in range(1, tries + 1):
        try:
            r = SESSION.get(url, params=params, timeout=timeout)
        except requests.RequestException as e:
            last = e
            wait = 5 * attempt
            log.warning("network error (%s), retry in %ss", e.__class__.__name__, wait)
            time.sleep(wait)
            continue
        if r.status_code in (429, 503) or r.status_code >= 500:
            last = SourceError(f"HTTP {r.status_code}")
            wait = min(15 * attempt, 120)
            log.warning("HTTP %s from %s, retry in %ss", r.status_code, url, wait)
            time.sleep(wait)
            continue
        if r.status_code == 400:
            raise BadRequest(f"HTTP 400 from {url}: {r.text[:300]}")
        if r.status_code >= 400:
            raise SourceError(f"HTTP {r.status_code} from {url}: {r.text[:300]}")
        return r.json() if as_json else r.text
    raise SourceError(f"giving up on {url} after {tries} tries: {last}")
