import sys
import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "crawler"))

from fetch import sanitize_reviews
from public_sample import select_course, main
from transform import FIELDS, category_edges, course_prices, flatten_categories, duration_minutes, lesson_type, pick, to_ts


class PublicSampleTest(unittest.TestCase):
    def test_course_price_package_selection(self):
        cases = [
            ({"price": {"FULL": 0, "CONTENT": 999}, "discounted_price": {"FULL": 0, "CONTENT": 500}}, (999, 500)),
            ({"price": {"FULL": 1000, "CONTENT": 800}, "discounted_price": {"FULL": 900, "CONTENT": 400}}, (1000, 900)),
            ({"price": {"FULL": 0, "CONTENT": 0, "UPGRADE": 500}}, (0, None)),
            ({"price": {"FULL": None, "CONTENT": None, "UPGRADE": 500}}, (None, None)),
            ({"price": {"FULL": 0, "CONTENT": 999}, "discounted_price": {"FULL": 100}}, (999, None)),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(course_prices(source), expected)

    def test_review_identity_is_not_saved(self):
        response = {"count": 1, "results": [{"id": 1, "user": {"full_name": "private"},
                    "review_description": "useful", "reply": {"text": "thanks", "user": "private"}}]}
        review = sanitize_reviews(response)["results"][0]
        self.assertNotIn("user", review)
        self.assertEqual(review["reply"], {"text": "thanks"})

    def test_public_course_fields_and_price_mapping(self):
        details = {"title": "course", "price": {"FULL": 100}, "discounted_price": {"FULL": 80},
                   "categories": {"id": 1, "slug": "test", "title": "test", "cover": "private-url"}}
        course = select_course(details, {"specifics": {}})
        self.assertNotIn("cover", course["categories"])
        self.assertEqual(pick(course, FIELDS["course"]["price"]), 100)
        self.assertEqual(pick(course, FIELDS["course"]["final_price"]), 80)

    def test_lesson_duration_and_types(self):
        self.assertEqual(duration_minutes('"12:49'), 13)
        self.assertEqual(lesson_type("lecture"), "video")
        self.assertEqual(lesson_type("assignment"), "exercise")
        self.assertEqual(lesson_type("online_project"), "exercise")

    def test_multiple_category_parents_and_repeated_descendants(self):
        categories = [
            {"slug": "root-one", "children": [{"slug": "shared"}]},
            {"slug": "root-two", "children": [{"slug": "shared", "children": [{"slug": "leaf"}]}]},
        ]
        self.assertEqual(category_edges(categories), {("shared", "root-one"), ("shared", "root-two"), ("leaf", "shared")})
        self.assertEqual({category["slug"] for category in flatten_categories(categories)},
                         {"root-one", "root-two", "shared", "leaf"})

    def test_timestamp_preserves_explicit_offset(self):
        self.assertEqual(to_ts("2026-01-01T12:30:00+03:30"), "2026-01-01 12:30:00+03:30")
        self.assertEqual(to_ts("2026-01-01T12:30:00"), "2026-01-01 12:30:00+00:00")

    def test_resume_fetches_only_missing_review_page(self):
        calls = []

        class FakeClient:
            def __init__(self, base_url):
                self.requests_made = 0

            def get_response(self, path):
                calls.append(("course", path))
                self.requests_made += 1
                return type("Response", (), {"text": "page"})()

            def get_json(self, path, params=None):
                calls.append(("json", path, params))
                self.requests_made += 1
                if params is None:
                    return []
                offset = params["offset"]
                next_url = ("https://maktabkhooneh.org/api/v1/courses/example-mk12/reviews/"
                            "?limit=6&offset=6&page=1") if offset == 0 else None
                return {"next": next_url, "results": [{"id": offset + 1, "user": {"id": 99}}]}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = root / "catalog"
            catalog.mkdir()
            (catalog / "page_1.json").write_text(json.dumps([{"slug_id": 12, "slug": "example"}]), encoding="utf-8")
            args = ["public_sample.py", "--ids", "12", "--catalog", str(catalog), "--out", str(root / "raw")]
            with patch("public_sample.Client", FakeClient), patch("public_sample.extract_page", return_value=({"slug_id": 12}, [])):
                with patch.object(sys, "argv", args + ["--review-pages", "1"]):
                    main()
                calls.clear()
                with patch.object(sys, "argv", args + ["--review-pages", "2", "--resume"]):
                    main()
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][2]["offset"], 6)
            saved = json.loads((root / "raw" / "reviews" / "12_000006.json").read_text(encoding="utf-8"))
            self.assertNotIn("user", saved["results"][0])


if __name__ == "__main__":
    unittest.main()
