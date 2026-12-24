#!/usr/bin/env python3
"""
fetch.py - polite, resumable crawler for the PUBLIC JSON API used by maktabkhooneh.org.

It only downloads raw JSON into data/raw/ (one file per request). Nothing is
cleaned here; crawler/transform.py turns the raw files into CSV files.

IMPORTANT - endpoints are NOT guaranteed
    The paths in ENDPOINTS below were collected from public descriptions of the
    site's API. Before a big run, open the site with browser DevTools
    (Network -> Fetch/XHR, filter "api/v1"), copy the real request paths and
    parameter names, and fix ENDPOINTS / PAGE_PARAMS. Use crawler/inspect_api.py
    to print the structure of any JSON response.

Rules respected
    * one request at a time, DELAY seconds between requests (+ random jitter)
    * retries with exponential backoff on 429 / 5xx / network errors (Retry-After honored)
    * stops immediately on 403 (access denied): talk to the TA, do not try to bypass it
    * only public pages / public API; no login, no private user data
    * resumable: a request whose output file already exists is skipped

Usage (from the project root):
    python crawler/fetch.py all                    # everything
    python crawler/fetch.py catalog                # list of courses only
    python crawler/fetch.py courses --limit 50     # details/curriculum/reviews of 50 courses
    python crawler/fetch.py all --base http://127.0.0.1:8765   # test against a local mock
"""
import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

import requests

# ----------------------------------------------------------------------------
# Configuration (edit here)
# ----------------------------------------------------------------------------
BASE_URL = "https://maktabkhooneh.org"
USER_AGENT = "AUT-DB-course-project/1.0 (student crawler; contact: alitehranijohari1384@gmail.com)"
DELAY = 1.0            # seconds between two requests (be gentle with the server)
JITTER = 0.4           # random extra delay in [0, JITTER]
TIMEOUT = 30           # seconds
MAX_RETRIES = 5
PAGE_SIZE = 100        # items per page for list endpoints
RAW = Path("data/raw")

# TODO(verify in DevTools): exact paths. {placeholders} are filled by this script.
ENDPOINTS = {
    "catalog":       "/api/v1/courses/categories/-/search/",   # seen in public projects
    "categories":    "/api/v1/courses/categories/",             # category tree
    "course":        "/api/v1/courses/{course_id}/",            # course detail
    "curriculum":    "/api/v1/courses/{course_id}/chapters/",   # chapters + lessons
    "reviews":       "/api/v1/courses/{course_id}/reviews/",    # public reviews (no reviewer names)
    "teacher":       "/api/v1/accounts/teacher/{slug}/",        # teacher profile
    "organizations": "/api/v1/organization/",                   # publishers
}
# names of the paging parameters (verify as well)
PAGE_PARAMS = {"page": "page", "limit": "limit", "offset": "offset"}


class AccessDenied(RuntimeError):
    pass


class Client:
    def __init__(self, base_url):
        self.base = base_url.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        self._last = 0.0
        self.requests_made = 0

    def _sleep_if_needed(self):
        wait = DELAY + random.uniform(0, JITTER) - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)

    def get_response(self, path, params=None):
        """GET with rate limit and retry; return a successful response or None."""
        url = self.base + path
        for attempt in range(1, MAX_RETRIES + 1):
            self._sleep_if_needed()
            try:
                r = self.s.get(url, params=params, timeout=TIMEOUT)
                self._last = time.time()
                self.requests_made += 1
            except requests.RequestException as e:
                backoff = min(60, 2 ** attempt)
                print(f"  network error ({e.__class__.__name__}), retry {attempt}/{MAX_RETRIES} in {backoff}s")
                time.sleep(backoff)
                continue
            if r.status_code == 200:
                return r
            if r.status_code == 404:
                return None
            if r.status_code in (401, 403):
                raise AccessDenied(f"{r.status_code} for {url} - stop and ask the TA (do not bypass).")
            if r.status_code == 429 or r.status_code >= 500:
                wait = int(r.headers.get("Retry-After", 0) or 0) or min(120, 5 * 2 ** attempt)
                print(f"  HTTP {r.status_code}, retry {attempt}/{MAX_RETRIES} in {wait}s")
                time.sleep(wait)
                continue
            print(f"  HTTP {r.status_code} for {url} - skipped")
            return None
        print(f"  giving up: {url}")
        return None

    def get_json(self, path, params=None):
        response = self.get_response(path, params)
        if response is None:
            return None
        try:
            return response.json()
        except ValueError:
            print(f"  not JSON: {self.base + path}")
            return None


def save(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)          # atomic: a half-written file is never seen as "done"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def items_of(payload):
    """List endpoints may answer with a bare list or {results|items|data: [...]}."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if isinstance(payload.get("courses"), dict):
            return items_of(payload["courses"])
        for k in ("results", "items", "data", "courses"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


def course_id_of(item):
    """Course id = number in the course URL (.../course/<slug>-mk<id>/)."""
    for k in ("slug_id", "id", "course_id"):
        if isinstance(item, dict) and item.get(k) not in (None, ""):
            try:
                return int(item[k])
            except (TypeError, ValueError):
                pass
    return None


def sanitize_reviews(data):
    allowed = {"id", "review_id", "rate", "rating", "stars", "score", "review_description",
               "comment", "text", "body", "content", "created_date", "created_at", "created",
               "date", "review_reply", "reply", "instructor_reply", "answer"}
    if isinstance(data, list):
        return [{key: ({field: value[field] for field in ("text", "body", "content", "title")
                        if field in value and isinstance(value[field], str)} if isinstance(value, dict) else value)
                 for key, value in item.items() if key in allowed and not isinstance(value, list)}
                for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        return {key: sanitize_reviews(value) if key == "results" else value
                for key, value in data.items() if key in ("count", "next", "previous", "results")}
    return data


# ----------------------------------------------------------------------------
# Crawl stages
# ----------------------------------------------------------------------------
def crawl_simple(c, name, path):
    out = RAW / f"{name}.json"
    if out.exists():
        print(f"[{name}] already downloaded")
        return
    data = c.get_json(path)
    if data is not None:
        save(out, data)
        print(f"[{name}] saved")


def crawl_catalog(c, max_pages=None):
    """Walk the paged course list; store each page. Stops at an empty page."""
    page = 1
    while True:
        out = RAW / "catalog" / f"page_{page:04d}.json"
        if out.exists():
            data = load(out)
            items = items_of(data)
        else:
            data = c.get_json(ENDPOINTS["catalog"],
                              {PAGE_PARAMS["page"]: page, PAGE_PARAMS["limit"]: PAGE_SIZE})
            if data is None:
                break
            items = items_of(data)
            if not items:
                break
            save(out, data)
            print(f"[catalog] page {page}: {len(items)} items")
        paging = data.get("courses", data) if isinstance(data, dict) else None
        if max_pages and page >= max_pages:
            break
        if isinstance(paging, dict) and "next" in paging:
            if not paging["next"]:
                break
        elif len(items) < PAGE_SIZE:
            break
        page += 1


def known_course_ids():
    ids = []
    seen = set()
    for f in sorted((RAW / "catalog").glob("page_*.json")):
        for it in items_of(load(f)):
            cid = course_id_of(it)
            if cid is not None and cid not in seen:        # source ids prevent duplicates
                seen.add(cid)
                ids.append(cid)
    return ids


def crawl_courses(c, limit=None):
    ids = known_course_ids()
    if limit:
        ids = ids[:limit]
    print(f"[courses] {len(ids)} course ids")
    for n, cid in enumerate(ids, 1):
        for kind in ("course", "curriculum"):
            out = RAW / kind / f"{cid}.json"
            if out.exists():
                continue
            data = c.get_json(ENDPOINTS[kind].format(course_id=cid))
            if data is not None:
                save(out, data)
        # reviews: page with offset until an empty page
        offset = 0
        while True:
            out = RAW / "reviews" / f"{cid}_{offset:06d}.json"
            if out.exists():
                items = items_of(load(out))
            else:
                data = c.get_json(ENDPOINTS["reviews"].format(course_id=cid),
                                  {PAGE_PARAMS["offset"]: offset, PAGE_PARAMS["limit"]: PAGE_SIZE})
                items = items_of(data) if data is not None else []
                if not items:
                    break
                save(out, sanitize_reviews(data))
            if len(items) < PAGE_SIZE:
                break
            offset += PAGE_SIZE
        if n % 25 == 0:
            print(f"[courses] {n}/{len(ids)} done, {c.requests_made} requests")


def teacher_slugs():
    slugs = set()
    for f in (RAW / "course").glob("*.json"):
        d = load(f)
        for t in (d.get("teachers") or d.get("instructors") or []) if isinstance(d, dict) else []:
            if isinstance(t, dict) and t.get("slug"):
                slugs.add(t["slug"])
    return sorted(slugs)


def crawl_teachers(c):
    slugs = teacher_slugs()
    print(f"[teachers] {len(slugs)} teachers")
    for slug in slugs:
        out = RAW / "teacher" / f"{slug}.json"
        if out.exists():
            continue
        data = c.get_json(ENDPOINTS["teacher"].format(slug=slug))
        if data is not None:
            save(out, data)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["all", "categories", "organizations", "catalog", "courses", "teachers"])
    ap.add_argument("--base", default=BASE_URL, help="base URL (use a local mock for tests)")
    ap.add_argument("--limit", type=int, help="only the first N courses (smoke test)")
    ap.add_argument("--max-pages", type=int, help="only the first N catalog pages")
    ap.add_argument("--delay", type=float, help="seconds between requests")
    a = ap.parse_args()

    global DELAY
    if a.delay is not None:
        DELAY = a.delay
    c = Client(a.base)
    try:
        if a.stage in ("all", "categories"):
            crawl_simple(c, "categories", ENDPOINTS["categories"])
        if a.stage in ("all", "organizations"):
            crawl_simple(c, "organizations", ENDPOINTS["organizations"])
        if a.stage in ("all", "catalog"):
            crawl_catalog(c, a.max_pages)
        if a.stage in ("all", "courses"):
            crawl_courses(c, a.limit)
        if a.stage in ("all", "teachers"):
            crawl_teachers(c)
    except AccessDenied as e:
        print("STOPPED:", e)
        sys.exit(2)
    except KeyboardInterrupt:
        print("interrupted - run the same command again to resume")
        sys.exit(130)
    print(f"finished, {c.requests_made} requests made")


if __name__ == "__main__":
    main()
