from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parent
output = root.parent / "phase2_submission_draft.zip"
if output.exists() and "--overwrite" not in sys.argv:
    raise SystemExit(f"Archive already exists: {output}")

files = [root / name for name in ("README.md", "requirements.txt", "build_real.sql", "load_synthetic.sql", "queries.sql", "make_submission.py")]
for folder, pattern in (("crawler", "*.py"), ("generator", "*.py"), ("tests", "*.py"),
                        ("data/real", "*.csv"), ("data/real", "*.json")):
    files.extend((root / folder).rglob(pattern))
files.append(root / "tests" / "smoke_test.sh")
files.extend(root / "docs" / name for name in ("ERD_phase2.drawio", "ERD_phase2.pdf", "report_phase2.md", "report_phase2.pdf", "COMMANDS_FA.md"))
with ZipFile(output, "w" if "--overwrite" in sys.argv else "x", compression=ZIP_DEFLATED) as archive:
    for path in sorted(set(files)):
        archive.write(path, Path("phase2") / path.relative_to(root))
print(f"Created {output} with {len(set(files))} files")
