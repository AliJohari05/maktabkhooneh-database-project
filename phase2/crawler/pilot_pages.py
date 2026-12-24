#!/usr/bin/env python3
"""Extract a small, explicitly selected sample from public course pages."""
import argparse
import csv
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

from fetch import BASE_URL, Client, course_id_of, items_of, load, save


class NuxtScript(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "__NUXT_DATA__":
            self.inside = True

    def handle_data(self, data):
        if self.inside:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.inside:
            self.inside = False


def dereference(nodes, reference, active=None):
    if not isinstance(reference, int) or isinstance(reference, bool) or reference < 0:
        return None
    if reference >= len(nodes):
        raise ValueError("Nuxt reference is outside the payload")
    active = set() if active is None else active
    if reference in active:
        raise ValueError("Circular Nuxt reference")
    value = nodes[reference]
    if isinstance(value, (dict, list)):
        active.add(reference)
        if isinstance(value, dict):
            result = {key: dereference(nodes, item, active) for key, item in value.items()}
        elif len(value) == 2 and value[0] in ("ShallowReactive", "Reactive", "Ref", "ShallowRef"):
            result = dereference(nodes, value[1], active)
        else:
            result = [dereference(nodes, item, active) for item in value]
        active.remove(reference)
        return result
    return value


def extract_page(html):
    parser = NuxtScript()
    parser.feed(html)
    if not parser.parts:
        raise ValueError("Public page does not contain Nuxt data")
    nodes = json.loads("".join(parser.parts))
    root = nodes[nodes[0][1]]
    data_ref = nodes[root["data"]]
    data = nodes[data_ref[1]] if isinstance(data_ref, list) else data_ref
    keys = [key for key in data if key.startswith("course-page:")]
    if len(keys) != 1:
        raise ValueError("Could not identify the course page data")
    page = nodes[data[keys[0]]]
    details = dereference(nodes, page["courseDetails"])
    chapters = dereference(nodes, page["chapterData"])
    if not isinstance(details, dict) or not isinstance(chapters, dict) or not isinstance(chapters.get("chapters"), list):
        raise ValueError("Course details or chapters are missing")
    return details, chapters["chapters"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", nargs="+", type=int, required=True, help="catalog slug_id values")
    parser.add_argument("--catalog", default="data/raw/catalog")
    parser.add_argument("--out", default="data/pilot")
    args = parser.parse_args()
    catalog = {}
    for path in sorted(Path(args.catalog).glob("page_*.json")):
        for course in items_of(load(path)):
            catalog.setdefault(course_id_of(course), course)
    missing = [course_id for course_id in args.ids if course_id not in catalog]
    if missing:
        parser.error(f"IDs absent from the saved catalog: {missing}")
    output = Path(args.out)
    if output.exists() and any(output.iterdir()):
        parser.error(f"Output directory is not empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    client = Client(BASE_URL)
    courses, chapter_rows, lesson_rows, comparisons = [], [], [], []
    for course_id in dict.fromkeys(args.ids):
        item = catalog[course_id]
        slug = item.get("slug")
        if not isinstance(slug, str) or not slug:
            raise ValueError(f"Course {course_id} has no catalog slug")
        path = "/course/" + quote(f"{slug}-mk{course_id}", safe="") + "/"
        response = client.get_response(path)
        if response is None:
            raise RuntimeError(f"Course page unavailable: {course_id}")
        details, chapters = extract_page(response.text)
        if details.get("slug_id") != course_id:
            raise ValueError(f"Source identifier mismatch for {course_id}")
        selected = {key: details.get(key) for key in ("id", "slug_id", "slug", "title", "level", "price", "discounted_price", "avg_rating", "published_date")}
        selected["catalog_id"] = item.get("id")
        selected["catalog_title"] = item.get("title")
        selected_chapters = []
        for number, chapter in enumerate(chapters, 1):
            if not isinstance(chapter, dict) or not isinstance(chapter.get("units"), list):
                raise ValueError(f"Invalid chapter in course {course_id}")
            units = [{key: unit.get(key) for key in ("id", "title", "type", "effort_time_in_minutes", "indexing")}
                     for unit in chapter["units"] if isinstance(unit, dict)]
            if len(units) != len(chapter["units"]):
                raise ValueError(f"Invalid lesson in course {course_id}")
            selected_chapters.append({"id": chapter.get("id"), "title": chapter.get("title"), "units": units})
            chapter_rows.append((course_id, number, chapter.get("id"), chapter.get("title")))
            lesson_rows.extend((course_id, number, lesson_number, unit["id"], unit["title"], unit["type"], unit["effort_time_in_minutes"])
                               for lesson_number, unit in enumerate(units, 1))
        selected["chapters"] = selected_chapters
        courses.append(selected)
        comparisons.append({"slug_id": course_id, "catalog_id": item.get("id"), "catalog_title": item.get("title"),
                            "page_title": details.get("title"), "title_matches": item.get("title") == details.get("title"),
                            "page_chapters": len(chapters), "page_lessons": sum(len(chapter["units"]) for chapter in chapters),
                            "catalog_units_count": item.get("units_count")})
    save(output / "selected_pages.json", courses)
    for filename, header, rows in (("chapters.csv", ("course_slug_id", "chapter_no", "source_id", "title"), chapter_rows),
                                   ("lessons.csv", ("course_slug_id", "chapter_no", "lesson_no", "source_id", "title", "type", "source_duration"), lesson_rows)):
        with (output / filename).open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(header)
            writer.writerows(rows)
    save(output / "comparison.json", comparisons)
    print(json.dumps(comparisons, ensure_ascii=True, indent=2))
    print(f"saved {len(courses)} courses, {len(chapter_rows)} chapters and {len(lesson_rows)} lessons in {output}")


if __name__ == "__main__":
    main()
