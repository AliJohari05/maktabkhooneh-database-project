# Phase 2: Maktabkhooneh Database

This project collects public course information, transforms it into relational data, loads it into PostgreSQL, and generates additional synthetic data for records unavailable from the public source.

## Contents

- `crawler/fetch.py`: paginated catalog collection and the shared HTTP client.
- `crawler/public_sample.py`: resumable collection of public course pages, curricula, categories, and review pages.
- `crawler/transform.py`: cleaning and conversion of the selected JSON data into CSV files.
- `data/real/`: transformed real data and the transformation report used to rebuild the database.
- `build_real.sql`: schema, constraints, and real-data import for an empty database.
- `generator/generate.py` and `load_synthetic.sql`: configurable synthetic-data generation and import.
- `queries.sql`: analytical and representative service queries.
- `docs/`: the phase 2 report and editable ER diagram.
- `docs/COMMANDS_FA.md`: step-by-step Windows commands and explanations in Persian.
- `tests/`: offline tests and a mock-server smoke test.

Raw collection files, generated synthetic data, Python environments, caches, and local archives are excluded from Git. The real CSV files required to rebuild the database are included. The report is written in Persian.

## Requirements

- Python 3.10 or newer.
- PostgreSQL 14 or newer, with `psql` and `createdb` available.
- Python packages listed in `requirements.txt`.

From the repository root on Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r phase2\requirements.txt
cd phase2
```

On macOS or Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r phase2/requirements.txt
cd phase2
```

Run the following commands from the `phase2` directory: the `\copy` paths in the SQL scripts are relative to the current working directory.

## Rebuild the database

Create a new, empty database and import the included real data. Use a different name if `maktab_phase2` already exists; do not run the schema creation script on a populated database.

```powershell
createdb -h localhost -U postgres -W maktab_phase2
psql -h localhost -U postgres -W -d maktab_phase2 -v ON_ERROR_STOP=1 -f build_real.sql
psql -h localhost -U postgres -W -d maktab_phase2 -v ON_ERROR_STOP=1 -f queries.sql
```

Enter the PostgreSQL password at each prompt. On Windows, if PostgreSQL is not in `PATH`, use the full path to its `bin` directory. The import scripts set the client encoding to UTF-8.

Generate and load synthetic data after importing the real dataset:

```powershell
..\.venv\Scripts\python.exe generator/generate.py --dsn 'host=localhost user=postgres dbname=maktab_phase2' --prompt-password --users 50 --orders 65 --seed 42
psql -h localhost -U postgres -W -d maktab_phase2 -v ON_ERROR_STOP=1 -f load_synthetic.sql
```

On macOS or Linux, replace the Python executable with `../.venv/bin/python`. The generator writes CSV files to `data/synthetic/`; the SQL script imports them in a transaction. Do not rerun the import after it has succeeded without first generating a fresh, compatible dataset. View row counts using `SELECT * FROM record_counts ORDER BY table_name;`.

## Collected data and limitations

The included snapshot contains 150 courses, 1,397 chapters, 11,003 lessons, and 897 reviews collected on December 23, 2026. At most the first six reviews per course were collected; the snapshot is not a complete collection of site reviews. Course details and curricula come from public course pages, while the catalog, categories, and reviews come from public JSON endpoints.

Review-author identifiers are excluded. To satisfy the schema's enrollment constraint, the import creates anonymous synthetic users and enrollments for real reviews, plus synthetic orders and payments where required. These rows do not represent actual purchases. The `record_counts` view distinguishes real and synthetic rows.

Twenty categories in the source have multiple parents. `category_parent` retains the observed relationships; the legacy `category.parent_id` stores only the first parent. Ten categories were observed in course details without a known parent in the collected category tree. Unknown time zones are currently assumed to be UTC; the source responses did not establish that this assumption is correct.

The stored price is the positive FULL package price if available, otherwise the positive CONTENT price; UPGRADE is excluded. Discounts are derived from the corresponding package; a missing package discount is stored as zero. The schema stores a missing price as zero and the transform report counts such cases; this snapshot has none. A positive package price does not establish whether all course content is paid. The sample uses the first two catalog pages in the site's default order and may be biased.

## Collect a new sample

Before collecting data, review the site's current terms and `robots.txt`. Requests are rate-limited, and access-denied responses stop collection. Only collect public data and avoid storing session information or media URLs.

From `phase2` in PowerShell:

```powershell
..\.venv\Scripts\python.exe crawler/fetch.py catalog --max-pages 2
..\.venv\Scripts\python.exe crawler/public_sample.py --limit 150 --review-pages 1 --out data/batch_raw
..\.venv\Scripts\python.exe crawler/transform.py --raw data/batch_raw --out data/real
```

The first command downloads a fresh catalog when no saved catalog exists. The collector requires a new or empty output directory. To resume an existing collection created by this tool, add `--resume` and keep the same review page size. Increasing `--review-pages` fetches additional review pages. The transform command overwrites CSV files in its output directory. The legacy `fetch.py all` path uses unverified endpoints and should not be used for a live crawl.

## Tests

Run the Python unit tests from `phase2`:

```powershell
..\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py' -v
```

On macOS or Linux, use `../.venv/bin/python`. The optional `tests/smoke_test.sh` uses a mock server and a temporary PostgreSQL database; inspect its prerequisites before running it.
