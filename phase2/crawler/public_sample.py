#!/usr/bin/env python3
"""Collect a bounded sample of public course metadata and anonymous reviews."""
import argparse
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from fetch import BASE_URL, Client, ENDPOINTS, course_id_of, items_of, load, sanitize_reviews, save
from pilot_pages import extract_page


def select_categories(categories):
    return [{"slug": category.get("slug"), "title": category.get("title"),
             "children": select_categories(category.get("children") or [])}
            for category in categories if isinstance(category, dict)]


def select_course(details, catalog):
    fields = ("id", "slug_id", "slug", "title", "description", "level", "price", "discounted_price",
              "certification", "published_date", "avg_rating", "prerequisite_description")
    result = {key: details.get(key) for key in fields}
    category = details.get("categories")
    if isinstance(category, dict):
        result["categories"] = {key: category.get(key) for key in ("id", "slug", "title")}
    elif isinstance(category, list):
        result["categories"] = [{key: item.get(key) for key in ("id", "slug", "title")}
                                for item in category if isinstance(item, dict)]
    else:
        result["categories"] = None
    result["no_of_students"] = catalog.get("no_of_students")
    result["specifics"] = {key: catalog.get("specifics", {}).get(key)
                           for key in ("avg_rating", "rating_count", "certification")}
    publisher = details.get("publisher")
    result["publisher"] = {key: publisher.get(key) for key in ("slug", "name")} if isinstance(publisher, dict) else None
    result["teachers"] = [{key: teacher.get(key) for key in ("slug", "full_name", "headline", "description")}
                          for teacher in details.get("teachers", []) if isinstance(teacher, dict)]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--ids", nargs="+", type=int)
    selection.add_argument("--limit", type=int, help="first N unique course identifiers from saved catalog")
    parser.add_argument("--catalog", default="data/raw/catalog")
    parser.add_argument("--out", default="data/sample_raw")
    parser.add_argument("--review-pages", type=int, default=1)
    parser.add_argument("--review-page-size", type=int, default=6)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.review_pages < 0 or not 1 <= args.review_page_size <= 100:
        parser.error("review-pages must be nonnegative and review-page-size must be between 1 and 100")
    if args.limit is not None and args.limit < 1:
        parser.error("limit must be positive")
    catalog = {}
    for path in sorted(Path(args.catalog).glob("page_*.json")):
        for item in items_of(load(path)):
            course_id = course_id_of(item)
            if course_id is not None:
                catalog.setdefault(course_id, item)
    selected_ids = list(dict.fromkeys(args.ids)) if args.ids else list(catalog)[:args.limit]
    if not selected_ids:
        parser.error("catalog has no course identifiers")
    missing = [course_id for course_id in selected_ids if course_id not in catalog]
    if missing:
        parser.error(f"IDs absent from catalog: {missing}")
    output = Path(args.out)
    manifest_path = output / "_collection.json"
    if output.exists() and any(output.iterdir()):
        if not args.resume or not manifest_path.exists():
            parser.error(f"Output directory is not empty; use --resume only for a collection created by this script: {output}")
        if load(manifest_path) != {"review_page_size": args.review_page_size}:
            parser.error("review-page-size must match the existing collection")
    output.mkdir(parents=True, exist_ok=True)
    if not manifest_path.exists():
        save(manifest_path, {"review_page_size": args.review_page_size})
    client = Client(BASE_URL)
    if not (output / "categories.json").exists():
        categories = client.get_json(ENDPOINTS["categories"])
        if not isinstance(categories, list):
            raise RuntimeError("Could not retrieve category tree")
        save(output / "categories.json", select_categories(categories))
    for course_id in selected_ids:
        item = catalog[course_id]
        slug = item.get("slug")
        if not isinstance(slug, str) or not slug:
            raise ValueError(f"Missing slug for {course_id}")
        course_path = quote(f"{slug}-mk{course_id}", safe="")
        course_file = output / "course" / f"{course_id}.json"
        curriculum_file = output / "curriculum" / f"{course_id}.json"
        if course_file.exists() and curriculum_file.exists():
            clean_chapters = load(curriculum_file)
        else:
            response = client.get_response(f"/course/{course_path}/")
            if response is None:
                raise RuntimeError(f"Course page unavailable: {course_id}")
            details, chapters = extract_page(response.text)
            if details.get("slug_id") != course_id:
                raise ValueError(f"Source identifier mismatch for {course_id}")
            clean_chapters = []
            for chapter in chapters:
                if not isinstance(chapter, dict) or not isinstance(chapter.get("units"), list):
                    raise ValueError(f"Invalid chapter in course {course_id}")
                units = [{key: unit.get(key) for key in ("id", "title", "type", "effort_time_in_minutes")}
                         for unit in chapter["units"] if isinstance(unit, dict)]
                if len(units) != len(chapter["units"]):
                    raise ValueError(f"Invalid lesson in course {course_id}")
                clean_chapters.append({"id": chapter.get("id"), "title": chapter.get("title"), "units": units})
            save(course_file, select_course(details, item))
            save(curriculum_file, clean_chapters)
        offset = 0
        for _ in range(args.review_pages):
            review_path = output / "reviews" / f"{course_id}_{offset:06d}.json"
            if review_path.exists():
                data = load(review_path)
            else:
                data = client.get_json(f"/api/v1/courses/{course_path}/reviews/",
                                       {"limit": args.review_page_size, "offset": offset, "page": 1})
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                raise RuntimeError(f"Unexpected review response for {course_id}")
            reviews = data["results"]
            if not review_path.exists():
                save(review_path, sanitize_reviews(data))
            if not data.get("next") or not reviews:
                break
            next_url = urlsplit(data["next"])
            expected_path = f"/api/v1/courses/{course_path}/reviews/"
            if next_url.netloc != urlsplit(BASE_URL).netloc or unquote(next_url.path) != unquote(expected_path):
                raise ValueError(f"Unexpected review next URL for {course_id}")
            params = parse_qs(next_url.query)
            next_offset = int(params.get("offset", ["-1"])[0])
            if next_offset <= offset or int(params.get("limit", [args.review_page_size])[0]) != args.review_page_size:
                raise ValueError(f"Invalid review pagination for {course_id}")
            offset = next_offset
        print(f"course {course_id}: {len(clean_chapters)} chapters, {sum(len(c['units']) for c in clean_chapters)} lessons")
    print(f"Saved bounded sample in {output}; requests: {client.requests_made}")


if __name__ == "__main__":
    main()
