#!/usr/bin/env python3
"""
mock_server.py - a FAKE local API used only to test crawler/fetch.py and crawler/transform.py.
The data below is invented test data. It must NEVER be submitted as real data.
Serves the same paths as ENDPOINTS in crawler/fetch.py.
"""
import json, random, re, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

random.seed(7)
CATS = [{"slug": "programming", "title": "Programming", "children": [
            {"slug": "python", "title": "Python", "children": []},
            {"slug": "web", "title": "Web", "children": [{"slug": "frontend", "title": "Frontend", "children": []}]}]},
        {"slug": "languages", "title": "Languages", "children": [{"slug": "english", "title": "English", "children": []}]}]
ORGS = [{"slug": "ut", "name": "University of Tehran"}, {"slug": "aut", "name": "Amirkabir University"}]
TEACHERS = [{"slug": f"teacher-{i}", "name": f"Teacher {i}"} for i in range(1, 9)]
LEAFS = ["python", "frontend", "english", "programming"]
LEVELS = ["مقدماتی", "متوسط", "پیشرفته", "weird-level"]
COURSES = []
for i in range(1, 41):
    price = random.choice([0, 0, 450000, 900000, 1500000, 2599000])
    disc = random.choice([0, 0, 20, 50])
    COURSES.append({
        "slug_id": 1000 + i, "slug": f"course-{i}", "title": f"Fake course {i}",
        "level": random.choice(LEVELS), "real_price": f"{price:,}",
        "discounted_price": round(price * (100 - disc) / 100), "students": random.randint(5, 4000),
        "rating": round(random.uniform(3, 5), 2) if i % 7 else None, "rating_count": random.randint(0, 300),
        "description": None if i % 9 == 0 else f"Description of fake course {i}",
        "teachers": random.sample(TEACHERS, k=random.randint(1, 2)),
        "organization": random.choice(ORGS + [None]),
        "categories": [{"slug": s} for s in random.sample(LEAFS, k=random.randint(1, 2))] if i % 11 else [],
        "has_certificate": bool(i % 2), "prerequisites": ["Basic computer skills"] if i % 3 == 0 else [],
        "created_at": f"2025-0{1 + i % 9}-1{i % 9}T10:00:00Z"})
COURSES[5]["slug"] = COURSES[4]["slug"]          # duplicate slug on purpose
COURSES[2]["prerequisites"] = [{"slug_id": 1001, "title": "linked prerequisite"}]
HITS = {"n": 0}

def curriculum(cid):
    chs = []
    for c in range(1, random.Random(cid).randint(2, 4)):
        chs.append({"title": f"Chapter {c}", "lessons": [
            {"title": f"Lesson {c}.{l}", "type": random.Random(cid + l).choice(["video", "video", "quiz", "text", "podcast"]),
             "duration": random.Random(cid * l).choice([300, 900, "05:30", "01:02:03", None])} for l in range(1, 5)]})
    return chs

def reviews(cid):
    n = 250 if cid == 1001 else random.Random(cid).randint(0, 12)
    out = [{"id": cid * 1000 + k, "rating": random.Random(k).choice([5, 5, 4, 4, 3, 2, 1]),
            "text": f"Fake review {k}", "created_at": "2026-0%d-1%dT09:30:00Z" % (1 + k % 9, k % 9),
            "reply": {"text": "Thanks!"} if k % 5 == 0 else None} for k in range(n)]
    if cid == 1002 and out:
        out.append(dict(out[0]))                              # duplicate review id
        out.append({"id": 999999, "rating": 6, "text": "bad rating"})
    return out

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, obj, headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}; p = u.path
        HITS["n"] += 1
        if HITS["n"] == 3:                                    # one 429 to exercise the retry logic
            return self.send(429, {"detail": "slow down"}, {"Retry-After": "1"})
        if p == "/api/v1/courses/categories/": return self.send(200, CATS)
        if p == "/api/v1/organization/": return self.send(200, {"results": ORGS})
        if p == "/api/v1/courses/categories/-/search/":
            lim, page = int(q.get("limit", 100)), int(q.get("page", 1))
            allc = COURSES + [COURSES[0]]                     # duplicate on purpose
            return self.send(200, {"results": allc[(page - 1) * lim: page * lim]})
        m = re.fullmatch(r"/api/v1/courses/(\d+)/(chapters|reviews)?/?", p)
        if m:
            cid = int(m.group(1)); c = next((c for c in COURSES if c["slug_id"] == cid), None)
            if not c: return self.send(404, {})
            if m.group(2) == "chapters": return self.send(200, {"results": curriculum(cid)})
            if m.group(2) == "reviews":
                off, lim = int(q.get("offset", 0)), int(q.get("limit", 100))
                return self.send(200, {"results": reviews(cid)[off: off + lim]})
            return self.send(200, c)
        m = re.fullmatch(r"/api/v1/accounts/teacher/([\w-]+)/", p)
        if m:
            t = next((t for t in TEACHERS if t["slug"] == m.group(1)), None)
            return self.send(200, {**t, "bio": f"Bio of {t['name']}", "headline": "Instructor"}) if t else self.send(404, {})
        self.send(404, {})

if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8765), H).serve_forever()
