#!/usr/bin/env python3
"""
transform.py - clean raw JSON (data/raw/) and write CSV files (data/real/) that
build_real.sql loads with \\copy.

Everything that depends on the real shape of the API is in the FIELDS table
below. Run crawler/inspect_api.py on a few raw files, then adjust the candidate
key names (the first existing key wins; dotted paths like "category.slug" work).

Cleaning rules (all counted in data/real/_transform_report.json)
    * duplicates removed by source key (course id, slug, review id)
    * missing / unparsable numbers -> empty (NULL in PostgreSQL)
    * unknown levels -> 'all_levels', unknown lesson types -> 'other'
    * course without category -> placeholder category "uncategorized"
    * reviews are anonymous (reviewer names are never read or stored)

Usage (project root):   python crawler/transform.py [--raw data/raw] [--out data/real]
"""
import argparse
import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

# ----------------------------------------------------------------------------
# Field mapping (edit after inspecting the real JSON)
# ----------------------------------------------------------------------------
FIELDS = {
    "course": {
        "id":          ["slug_id", "id", "course_id"],
        "title":       ["title", "name"],
        "slug":        ["slug"],
        "description": ["description", "summary", "about"],
        "level":       ["level", "level_title", "difficulty"],
        "price":       ["price.FULL", "prices.real", "real_price", "price", "list_price"],
        "final_price": ["discounted_price.FULL", "prices.discounted", "discounted_price", "final_price", "price_to_pay"],
        "discount":    ["discount", "discount_pct", "discount_percent"],
        "discount_ends": ["discount_ends", "discount_end", "discount_expire"],
        "certificate": ["specifics.certification", "has_certification", "has_certificate", "certification", "certificate", "features.certificate"],
        "created_at":  ["published_date", "created_at", "created", "published_at", "updated_at"],
        "students":    ["no_of_students", "students", "students_count", "student_count"],
        "rating":      ["specifics.avg_rating", "rating", "rate", "avg_rating", "average_rating"],
        "rating_count": ["specifics.rating_count", "rating_count", "rates_count", "reviews_count"],
        "teachers":    ["teachers", "instructors"],
        "organization": ["organization", "publisher"],
        "categories":  ["categories", "category"],
        "prerequisites": ["prerequisite_description", "prerequisites", "requirements"],
    },
    "teacher": {
        "slug": ["slug"], "name": ["name", "full_name", "title"],
        "headline": ["headline", "job_title", "title", "position"],
        "bio": ["bio", "about", "description", "biography"],
    },
    "category": {
        "slug": ["slug"], "name": ["title", "name"], "children": ["children", "sub_categories"],
        "parent": ["parent_slug", "parent"],
    },
    "organization": {"slug": ["slug"], "name": ["name", "title"]},
    "chapter": {"title": ["title", "name"], "lessons": ["lessons", "units", "items"]},
    "lesson": {"title": ["title", "name"], "type": ["type", "kind", "lesson_type"],
               "duration": ["effort_time_in_minutes", "duration", "duration_seconds", "length"]},
    "review": {"id": ["id", "review_id"], "rating": ["rating", "stars", "rate", "score"],
               "comment": ["review_description", "comment", "text", "body", "content"],
               "created_at": ["created_date", "created_at", "created", "date"],
               "reply": ["review_reply", "reply", "instructor_reply", "answer"]},
}
DURATION_UNIT = "seconds"       # unit of a NUMERIC lesson duration in the API (verify): seconds | minutes

LEVEL_MAP = {                    # lower-cased source label -> database value
    "beginner": "beginner", "مقدماتی": "beginner", "intermediate": "intermediate",
    "متوسط": "intermediate", "advanced": "advanced", "پیشرفته": "advanced",
    "all": "all_levels", "all_levels": "all_levels", "همه سطوح": "all_levels", "مقدماتی تا پیشرفته": "all_levels",
}
CRAWL_TS = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00")


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def pick(d, paths, default=None):
    """First existing, non-empty value among candidate (dotted) key paths."""
    if not isinstance(d, dict):
        return default
    for p in paths:
        cur = d
        for part in p.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                break
        if cur not in (None, ""):
            return cur
    return default


def to_int(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(round(v))
    v = re.sub(r"[^\d.\-]", "", str(v).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")))
    try:
        return int(round(float(v)))
    except ValueError:
        return None


def course_prices(course):
    prices = course.get("price")
    discounted = course.get("discounted_price")
    if isinstance(prices, dict) and ("FULL" in prices or "CONTENT" in prices):
        full = to_int(prices.get("FULL"))
        content = to_int(prices.get("CONTENT"))
        kind = "FULL" if full is not None and full > 0 else "CONTENT" if content is not None and content > 0 else "FULL" if full is not None else "CONTENT"
        price = to_int(prices.get(kind))
        final = to_int(discounted.get(kind)) if isinstance(discounted, dict) else None
        return price, final
    return to_int(pick(course, FIELDS["course"]["price"])), to_int(pick(course, FIELDS["course"]["final_price"]))


def to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def to_ts(v):
    """Preserve an ISO offset; assume UTC when the source omits it."""
    if not v:
        return None
    try:
        parsed = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.isoformat(sep=" ")


def to_bool(v):
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    return str(v).strip().lower() in ("1", "true", "yes", "بله")


def text(v):
    if v is None:
        return None
    if isinstance(v, dict):                       # e.g. {"text": "..."}
        v = pick(v, ["text", "body", "content", "title"])
    v = re.sub(r"\s+", " ", str(v)).strip() if v is not None else None
    return v or None


def duration_minutes(v):
    if v is None:
        return 0
    if isinstance(v, str) and ":" in v:           # "HH:MM:SS" or "MM:SS"
        parts = [to_int(x) or 0 for x in v.split(":")]
        secs = parts[-1] + 60 * parts[-2] + (3600 * parts[-3] if len(parts) > 2 else 0)
        return max(0, round(secs / 60))
    n = to_float(v)
    if n is None or n < 0:
        return 0
    return round(n / 60) if DURATION_UNIT == "seconds" else round(n)


def lesson_type(v):
    t = (text(v) or "").lower()
    if any(k in t for k in ("video", "lecture", "ویدیو", "ویدئو")):
        return "video"
    if any(k in t for k in ("quiz", "exam", "آزمون", "کوییز")):
        return "quiz"
    if any(k in t for k in ("text", "article", "متن", "مقاله", "pdf")):
        return "text"
    if any(k in t for k in ("exercise", "assignment", "project", "تمرین", "پروژه")):
        return "exercise"
    return "other"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def items_of(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("results", "items", "data", "courses", "chapters"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


class Writer:
    def __init__(self, out, name, header):
        self.f = open(Path(out) / name, "w", newline="", encoding="utf-8")
        self.w = csv.writer(self.f)
        self.w.writerow(header)
        self.n = 0

    def row(self, *vals):
        self.w.writerow(["" if v is None else v for v in vals])
        self.n += 1

    def close(self):
        self.f.close()


# ----------------------------------------------------------------------------
# main transformation
# ----------------------------------------------------------------------------
def flatten_categories(payload):
    """-> list of dicts {slug, name, parent_slug} from a nested or a flat list."""
    F = FIELDS["category"]
    out, seen = [], set()

    def walk(nodes, parent_slug):
        for n in nodes:
            slug = text(pick(n, F["slug"]))
            if not slug:
                continue
            if slug not in seen:
                seen.add(slug)
                p = pick(n, F["parent"])
                if isinstance(p, dict):
                    p = pick(p, F["slug"])
                out.append({"slug": slug, "name": text(pick(n, F["name"])) or slug,
                            "parent_slug": parent_slug or (text(p) if p else None)})
            walk(pick(n, F["children"], []) or [], slug)

    walk(items_of(payload), None)
    return out


def category_parent_conflicts(payload):
    parents = {}

    def walk(nodes, parent):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            slug = text(pick(node, FIELDS["category"]["slug"]))
            if not slug:
                continue
            parents.setdefault(slug, set()).add(parent)
            children = pick(node, FIELDS["category"]["children"], [])
            if isinstance(children, list):
                walk(children, slug)

    walk(items_of(payload), None)
    return sum(len(values) > 1 for values in parents.values())


def category_edges(payload):
    edges = set()

    def walk(nodes, parent):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            slug = text(pick(node, FIELDS["category"]["slug"]))
            if not slug:
                continue
            source_parent = pick(node, FIELDS["category"]["parent"])
            if isinstance(source_parent, dict):
                source_parent = pick(source_parent, FIELDS["category"]["slug"])
            actual_parent = parent or (text(source_parent) if source_parent else None)
            if actual_parent and actual_parent != slug:
                edges.add((slug, actual_parent))
            children = pick(node, FIELDS["category"]["children"], [])
            if isinstance(children, list):
                walk(children, slug)

    walk(items_of(payload), None)
    return edges


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="data/raw")
    ap.add_argument("--out", default="data/real")
    a = ap.parse_args()
    raw, out = Path(a.raw), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rep = {"notes": []}

    # ---- categories (ids are assigned here; slug is the source key) ----------
    category_data = read_json(raw / "categories.json") if (raw / "categories.json").exists() else []
    cats = flatten_categories(category_data)
    rep["categories_with_multiple_source_parents"] = category_parent_conflicts(category_data)
    known_slugs = {category["slug"] for category in cats}
    added_categories = 0
    for path in sorted((raw / "course").glob("*.json")) if (raw / "course").exists() else []:
        source_categories = pick(read_json(path), FIELDS["course"]["categories"], [])
        source_categories = source_categories if isinstance(source_categories, list) else [source_categories]
        for category in source_categories:
            if not isinstance(category, dict):
                continue
            slug = text(pick(category, FIELDS["category"]["slug"]))
            if slug and slug not in known_slugs:
                cats.append({"slug": slug, "name": text(pick(category, FIELDS["category"]["name"])) or slug,
                             "parent_slug": None})
                known_slugs.add(slug)
                added_categories += 1
    rep["categories_from_course_only"] = added_categories
    cats.append({"slug": "uncategorized", "name": "Uncategorized", "parent_slug": None})  # placeholder
    cat_id = {c["slug"]: i for i, c in enumerate(cats, 1)}
    depth = {}
    def d(slug):
        if slug in depth:
            return depth[slug]
        p = next((c["parent_slug"] for c in cats if c["slug"] == slug), None)
        depth[slug] = 0 if not p or p == slug else 1 + d(p)
        return depth[slug]
    for c in cats:
        d(c["slug"])
    w = Writer(out, "category.csv", ["category_id", "name", "slug", "parent_id"])
    for c in cats:
        pid = cat_id.get(c["parent_slug"]) if c["parent_slug"] != c["slug"] else None
        w.row(cat_id[c["slug"]], c["name"][:200], c["slug"][:200], pid)
    w.close()
    rep["categories"] = len(cats)
    edges = category_edges(category_data)
    unknown_edges = [(child, parent) for child, parent in edges if child not in cat_id or parent not in cat_id]
    if unknown_edges:
        raise ValueError(f"Category relationships refer to missing categories: {unknown_edges[:5]}")
    w = Writer(out, "category_parent.csv", ["category_id", "parent_id"])
    for child, parent in sorted(edges):
        w.row(cat_id[child], cat_id[parent])
    w.close()
    rep["category_parent_relationships"] = len(edges)

    # ---- organizations ------------------------------------------------------
    F = FIELDS["organization"]
    orgs = {}
    if (raw / "organizations.json").exists():
        for o in items_of(read_json(raw / "organizations.json")):
            slug = text(pick(o, F["slug"]))
            if slug and slug not in orgs:
                orgs[slug] = text(pick(o, F["name"])) or slug

    # ---- courses ------------------------------------------------------------
    C = FIELDS["course"]
    courses, teacher_names, course_teachers, prereq_links = {}, {}, [], []
    stats = {"course_files": 0, "dup_courses": 0, "no_title": 0, "no_category": 0,
             "unknown_level": 0, "null_price": 0, "null_description": 0, "null_rating": 0}
    for f in sorted((raw / "course").glob("*.json")) if (raw / "course").exists() else []:
        stats["course_files"] += 1
        c = read_json(f)
        cid = to_int(pick(c, C["id"])) or to_int(f.stem)
        if cid is None or cid in courses:
            stats["dup_courses"] += 1
            continue
        title = text(pick(c, C["title"]))
        if not title:
            stats["no_title"] += 1
            continue
        # category: choose the deepest of the listed categories
        raw_cats = pick(c, C["categories"], [])
        raw_cats = raw_cats if isinstance(raw_cats, list) else [raw_cats]
        slugs = [text(x if not isinstance(x, dict) else pick(x, FIELDS["category"]["slug"])) for x in raw_cats if x]
        slugs = [s for s in slugs if s in cat_id]
        if not slugs:
            stats["no_category"] += 1
            slug = "uncategorized"
        else:
            slug = max(slugs, key=lambda s: depth.get(s, 0))
        # level
        lvl_src = (text(pick(c, C["level"])) or "").lower()
        level = LEVEL_MAP.get(lvl_src)
        if level is None:
            stats["unknown_level"] += 1
            level = "all_levels"
        # prices (Toman)
        price, final = course_prices(c)
        if price is None and final is not None:
            price = final
        if price is None:
            stats["null_price"] += 1
            price = 0
        disc = to_float(pick(c, C["discount"]))
        if isinstance(c.get("price"), dict) and final is None:
            disc = None
        if final is not None and price and final <= price:
            disc = round(100 * (price - final) / price)
        elif disc is not None and 0 < disc <= 1:
            disc = disc * 100
        disc = int(min(100, max(0, round(disc or 0))))
        # organization
        o = pick(c, C["organization"])
        oslug = text(pick(o, FIELDS["organization"]["slug"])) if isinstance(o, dict) else None
        if oslug and oslug not in orgs:
            orgs[oslug] = text(pick(o, FIELDS["organization"]["name"])) or oslug
        desc = text(pick(c, C["description"]))
        stats["null_description"] += desc is None
        rating = to_float(pick(c, C["rating"]))
        stats["null_rating"] += rating is None
        # prerequisites: free text on the site (list of strings) -> one text field
        pre = pick(c, C["prerequisites"], [])
        pre_text = "; ".join(filter(None, (text(x) for x in (pre if isinstance(pre, list) else [pre])))) or None
        courses[cid] = dict(
            id=cid, title=title[:300], slug=text(pick(c, C["slug"])), description=desc, level=level,
            price=max(0, price), discount=disc, cert=to_bool(pick(c, C["certificate"])),
            created=to_ts(pick(c, C["created_at"])) or CRAWL_TS, cat=cat_id[slug], org=oslug,
            ends=to_ts(pick(c, C["discount_ends"])), pre=pre_text,
            students=to_int(pick(c, C["students"])), rating=rating if rating is None else round(rating, 2),
            rcnt=to_int(pick(c, C["rating_count"])))
        for t in pick(c, C["teachers"], []) or []:
            tslug = text(pick(t, FIELDS["teacher"]["slug"]))
            if tslug:
                teacher_names.setdefault(tslug, text(pick(t, FIELDS["teacher"]["name"])) or tslug)
                course_teachers.append((cid, tslug))
        # prerequisite links (only when the source gives course ids)
        for x in (pre if isinstance(pre, list) else []):
            if isinstance(x, dict) and to_int(pick(x, C["id"])):
                prereq_links.append((cid, to_int(pick(x, C["id"]))))

    # slugs must be unique: keep the first course for each slug
    seen_slug = set()
    for cid in sorted(courses):
        s = courses[cid]["slug"]
        if s in seen_slug:
            courses[cid]["slug"] = None
        elif s:
            seen_slug.add(s)

    org_id = {s: i for i, s in enumerate(sorted(orgs), 1)}
    w = Writer(out, "organization.csv", ["organization_id", "name", "slug"])
    for s in sorted(orgs):
        w.row(org_id[s], orgs[s][:200], s[:200])
    w.close()

    w = Writer(out, "course.csv", [
        "course_id", "title", "slug", "description", "level", "price", "discount_percent",
        "has_certificate", "status", "created_at", "category_id", "organization_id",
        "discount_ends_at", "prerequisites_text", "source_students", "source_rating_avg", "source_rating_cnt"])
    for cid in sorted(courses):
        k = courses[cid]
        w.row(cid, k["title"], k["slug"], k["description"], k["level"], k["price"], k["discount"],
              "t" if k["cert"] else "f", "published", k["created"], k["cat"], org_id.get(k["org"]),
              k["ends"], k["pre"], k["students"], k["rating"], k["rcnt"])
    w.close()

    # ---- teachers -> users (real public profile) + instructor ----------------
    T = FIELDS["teacher"]
    tslugs = sorted(teacher_names)
    uid = {s: i for i, s in enumerate(tslugs, 1)}
    wu = Writer(out, "users_instructor.csv", ["user_id", "full_name", "email", "password_hash", "phone", "created_at", "data_origin"])
    wi = Writer(out, "instructor.csv", ["user_id", "slug", "headline", "bio"])
    for s in tslugs:
        p = raw / "teacher" / f"{s}.json"
        td = read_json(p) if p.exists() else {}
        name = text(pick(td, T["name"])) or teacher_names[s]
        # public profile data is real; e-mail/password are placeholders (never real accounts)
        wu.row(uid[s], name[:100], f"teacher{uid[s]}@instructor.example", "!", None, CRAWL_TS, "real")
        wi.row(uid[s], s[:200], (text(pick(td, T["headline"])) or "")[:300] or None, text(pick(td, T["bio"])))
    wu.close(); wi.close()
    w = Writer(out, "course_instructor.csv", ["course_id", "instructor_id"])
    for cid, s in sorted(set(course_teachers)):
        w.row(cid, uid[s])
    w.close()

    w = Writer(out, "prerequisite.csv", ["course_id", "required_course_id"])
    for a_, b_ in sorted(set(prereq_links)):
        if a_ != b_ and a_ in courses and b_ in courses:
            w.row(a_, b_)
    w.close()

    # ---- curriculum: chapter + lesson (weak entities: numbering by order) ----
    wc = Writer(out, "chapter.csv", ["course_id", "chapter_no", "title"])
    wl = Writer(out, "lesson.csv", ["course_id", "chapter_no", "lesson_no", "title", "type", "duration_min"])
    unknown_type = 0
    for cid in sorted(courses):
        p = raw / "curriculum" / f"{cid}.json"
        if not p.exists():
            continue
        for ci, ch in enumerate(items_of(read_json(p)), 1):
            wc.row(cid, ci, (text(pick(ch, FIELDS["chapter"]["title"])) or f"Chapter {ci}")[:400])
            for li, ls in enumerate(pick(ch, FIELDS["chapter"]["lessons"], []) or [], 1):
                t = lesson_type(pick(ls, FIELDS["lesson"]["type"]))
                unknown_type += t == "other"
                wl.row(cid, ci, li, (text(pick(ls, FIELDS["lesson"]["title"])) or f"Lesson {li}")[:400], t,
                       duration_minutes(pick(ls, FIELDS["lesson"]["duration"])))
    wc.close(); wl.close()
    stats["lessons_type_other"] = unknown_type

    # ---- reviews (anonymous; loaded into stage_review) -----------------------
    R = FIELDS["review"]
    seen_rev, rej = set(), {"dup": 0, "bad_rating": 0, "no_course": 0}
    w = Writer(out, "stage_review.csv", ["source_id", "course_id", "rating", "comment", "created_at", "instructor_reply"])
    for f in sorted((raw / "reviews").glob("*.json")) if (raw / "reviews").exists() else []:
        cid = to_int(f.stem.split("_")[0])
        if cid not in courses:
            rej["no_course"] += 1
            continue
        for r in items_of(read_json(f)):
            rating = to_int(pick(r, R["rating"]))
            comment = text(pick(r, R["comment"]))
            sid = to_int(pick(r, R["id"]))
            if sid is None:                         # stable synthetic key when the API has no id
                key = f"{cid}|{comment}|{pick(r, R['created_at'])}".encode("utf-8")
                sid = int(hashlib.md5(key).hexdigest()[:12], 16)
            if sid in seen_rev:
                rej["dup"] += 1
                continue
            if rating is None or not 1 <= rating <= 5:
                rej["bad_rating"] += 1
                continue
            seen_rev.add(sid)
            w.row(sid, cid, rating, comment, to_ts(pick(r, R["created_at"])) or CRAWL_TS, text(pick(r, R["reply"])))
    w.close()

    rep.update(stats)
    rep["rejected_reviews"] = rej
    rep["rows"] = {n: sum(1 for _ in open(out / n, encoding="utf-8")) - 1 for n in sorted(p.name for p in out.glob("*.csv"))}
    (out / "_transform_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
