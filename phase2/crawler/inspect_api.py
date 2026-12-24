#!/usr/bin/env python3
"""
inspect_api.py - print the key structure of a JSON response (or of a saved raw file).

Use it first, on a handful of records, to learn the real field names before you
edit FIELDS in crawler/transform.py.

    python crawler/inspect_api.py https://maktabkhooneh.org/api/v1/courses/1318/
    python crawler/inspect_api.py data/raw/course/1318.json
"""
import json
import sys
from pathlib import Path

import requests


def show(obj, indent=0, key="$", max_list=1):
    pad = "  " * indent
    if isinstance(obj, dict):
        print(f"{pad}{key}: object ({len(obj)} keys)")
        for k, v in obj.items():
            show(v, indent + 1, k)
    elif isinstance(obj, list):
        print(f"{pad}{key}: list ({len(obj)} items)")
        for v in obj[:max_list]:
            show(v, indent + 1, "[0]")
    else:
        sample = repr(obj)
        print(f"{pad}{key}: {type(obj).__name__} = {sample[:60]}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    src = sys.argv[1]
    if src.startswith("http"):
        data = requests.get(src, timeout=30, headers={"User-Agent": "AUT-DB-course-project/1.0"}).json()
    else:
        data = json.loads(Path(src).read_text(encoding="utf-8"))
    show(data)
