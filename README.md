# FHIR migration exercise

A local Django REST API and Vue interface for a small sample of synthetic patient records. The [production migration plan](Plan.md) covers the 50,000-patient scenario.

## Run locally

Prerequisites are Python 3.12 or newer, Node.js 22.12 or newer, npm, and network access to the public HAPI FHIR R4 sandbox for the import. Use synthetic data only. The sample database is local and gitignored.

From the repository root:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
cd backend
python manage.py migrate
python manage.py import_fhir --limit 10
python manage.py runserver
```

On Windows PowerShell, run these commands from the repository root:

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
& .\.venv\Scripts\python.exe backend/manage.py migrate
& .\.venv\Scripts\python.exe backend/manage.py import_fhir --limit 10
& .\.venv\Scripts\python.exe backend/manage.py runserver
```

In a second terminal, from the repository root:

```sh
cd frontend
npm ci
npm run dev
```

Open <http://localhost:5173> and select a patient. Vite forwards `/api` to Django on port 8000. The API exposes `GET /api/patients/` and `GET /api/patients/{id}/`, where `id` is the local ID returned by the list endpoint.

## Import up to 50,000 patients

From `backend/` with the Python environment active:

```sh
python manage.py migrate
python manage.py import_fhir --full --limit 50000
```

Full mode pages through all eligible patients, including patients without observations, until it reaches the limit or the source runs out of results. It stores a local inventory before fetching observations in groups of 20 patients and paces requests to at most five per second. Each batch commits its data and checkpoint together. Run the same command after an interruption to resume the pending batches. If the interruption happened while listing patients, the next attempt rebuilds the inventory.

Use `--full --limit 2` to check this path against the public sandbox with a small load. The larger command uses whatever synthetic records are available at the time. Use the offline scale test below to reproduce the target volume.

## Import behavior

- Sample mode requests up to 25 recently updated patients with at least one final observation. It imports their observations across all FHIR R4 statuses, following the sandbox's next-page links. Patients whose observations require more than ten pages are reported and skipped as a whole. The local reader returns the full imported list.
- Each patient and its observations are written together after their upstream reads finish. The command retries connection failures, timeouts, HTTP 429 and 5xx with bounded backoff. For a longer `Retry-After`, it stops and reports that the import should be retried later. On an upstream failure, completed patients remain saved.
- Unique FHIR IDs make reruns safe for records fetched again. The command reports skips for resources with invalid IDs, observations with invalid statuses or missing codes, and mismatched patient references. Previously imported records stay in the database.
- The mapper keeps partial birth dates, quantity comparators, absence reasons and observation components. It stores readable result text for common FHIR value types. Unsupported structured values keep their type so the UI can report the limitation. The reader marks entered-in-error observations as retracted.

The HTTP client handles FHIR Bundles, the mapper converts resources, and the importer owns the SQLite transaction. This keeps the API and UI independent of the upstream server once an import has completed.

## Verify

From `backend/` with the Python environment active:

```sh
python manage.py test
python manage.py makemigrations --check --dry-run
```

The tests use synthetic fixtures and stub HTTP responses. They cover mapping, patient-to-observation associations, idempotent re-import, upstream retries, a failure midway through observation retrieval, database rollback and the read API. Run `npm run build` from `frontend/` to verify the Vue bundle.

The opt-in scale test exercises the full import command against an isolated SQLite database with 50,000 synthetic patients and 500,000 synthetic observations. From `backend/`:

```sh
RUN_FHIR_SCALE_TEST=1 python manage.py test records.tests.test_scale
```

In PowerShell, set `$env:RUN_FHIR_SCALE_TEST = "1"` before running `python manage.py test records.tests.test_scale`.

## What I would do next

Run a pilot against the actual legacy source to measure payload sizes and validate its ordering and deletion guarantees. Use those results to implement version guards, deletion handling, quarantine reporting and cutover reconciliation as described in [Plan.md](Plan.md).

## AI use

Claude helped explore the HAPI sandbox and draft the plan and decision log. Codex reviewed and revised the plan, implemented the Django/Vue slice, and wrote and ran the tests. [DECISIONS.md](DECISIONS.md) records the final design decisions.
