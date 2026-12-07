# Migration plan: 50,000 patients from FHIR R4 to an internal service

**Ground rules.** Read from the source, make each step safe to rerun, record why any fetched resource was dropped, and reconcile the data before cutover.

**Stack:** Python; the new service in Django + DRF on PostgreSQL (Cloud SQL); Temporal to orchestrate; Cloud Storage for raw data; all on GCP.

## 1. Approach

Read-only queries against the sandbox shaped the design:

- Pages hold at most 500 records and no total, so we follow `next` links and count with `_summary=count`.
- `next` links are server-side cursors that expire, so they cannot be checkpoints.
- One search accepts many patients (`subject=Patient/a,Patient/b`), so a batch is 20 patients.
- Some records lack names, dates, codes or a patient; the mapper must expect gaps.
- The server supports FHIR Bulk Data (`$export`).

```
FHIR API ─> 1. list IDs ──────> 2. fetch batch ─> 3. map + load ─────> 4. validate ─> cutover
            migration_patient   raw JSON in GCS   Django bulk upsert
            (Postgres)          (encrypted)       └─> quarantine (with reason)
```

1. **List** every patient ID (`_elements=id`, sorted by `_lastUpdated,_id`, about 100 requests) into a `migration_patient` table with a batch number and a status: pending, done or failed. This table is the checkpoint. If a cursor expires while listing, the listing simply restarts; it is cheap.
2. **Fetch** one batch's patients and observations, all pages or nothing, and write the raw JSON to Cloud Storage. A mapping fix then never re-reads the source.
3. **Map and load.** Pure functions map FHIR to internal rows; the service's bulk endpoint upserts them, so its validation still applies. The batch is marked done only after the service confirms.

If the source supports and approves `$export`, download the manifest's NDJSON to Cloud Storage and build the patient checkpoint from the exported IDs.

**Reliability.** Use one Temporal workflow per run and one retryable activity per batch. A crash after loading can cause the activity to run again. FHIR [`meta.versionId`](https://hl7.org/fhir/R4/http.html#vread) identifies a revision. Use a source-guaranteed sequence to order revisions. In one transaction, reject a lower sequence and accept a matching sequence only if `mapper_version` increased. Upsert accepted revisions on `(source_system, source_id)` and replace their observation components in that transaction. Retain the sequence for deletions to prevent stale retries from restoring them. Temporal sees only batch IDs and counts. Split batches that repeatedly fail on record-specific errors.

**API limits.** Agree on a rate and window with the source owner. Workers share a Redis token bucket and bound concurrent batches. Retry timeouts, 429 and 5xx with exponential backoff and jitter, honoring `Retry-After`. Persistent errors pause the workflow. At 20 patients per batch, two searches per batch and about 100 inventory pages give roughly 5,100 requests before extra pages (17 minutes at five requests per second). A 1% pilot measures page counts and patient-level variation.

**Observability.** Each batch records fetched, loaded and quarantined counts. Cloud Monitoring shows progress, latency, retries and quarantine reasons, and alerts on high error rates or no progress for 15 minutes.

**Changes during the run.** Record the source time at the start and fetch `Patient` and `Observation` deltas separately using overlapping `_lastUpdated` windows. Apply deletions from `_history` or an agreed feed. If the source lacks reliable revision ordering or deletions, rebuild in fresh isolated tables under a source write freeze, with writes confined to the new import run. Use the pilot to size that window.

## 2. Data mapping

The internal model, in PostgreSQL:

```
patient               source_system, source_id, source_version, source_sequence, mrn, identifiers (JSON), family_name,
                      given_names, name_text, gender, birth_date_text, birth_date_precision, deceased,
                      replaced_by → patient
observation           patient → patient, source_*, status, category, code_system, code, display,
                      codings (JSON), value_type, value_number, value_text, comparator, unit,
                      value_code, value_raw, data_absent_reason, interpretation,
                      effective_text, effective_precision, effective_utc, flags
observation_component observation → observation, position, code and value columns as above
quarantine            resource_type, source_id, reason          (no clinical content)
every row also has    run_id, mapper_version
```

Simplify the shape, but never invent or silently lose clinical meaning:

| Field | Rule |
|---|---|
| **Patient** name | `official`, then `usual`, then any not `old`; names given only as text go to `name_text` and are not split |
| birth date | text plus precision, because `1980-03` is valid FHIR and a date column would invent a day |
| gender, deceased | absent stays null; it does not mean "unknown" or "alive" |
| identifiers, merges | the MRN gets a column; every identifier in use is kept; a `replaced-by` link points to the surviving patient |
| **Observation** code | LOINC if present, else the first coding; every coding is kept; text-only codes accepted and flagged |
| value | `value[x]` (11 possible types) becomes fixed columns plus `value_type`; quantities keep number, unit and comparator (`<0.01` is not `0.01`); unsupported types stay raw JSON; a missing value keeps its `dataAbsentReason`, and `interpretation` (high, low) is kept |
| components | child rows, so systolic and diastolic stay one measurement |
| date | text as written, its precision, and a UTC value used only for sorting |
| status | kept, including `entered-in-error`, so a retracted result is never shown as valid |

Quarantine patients without an ID and fetched in-scope observations without an ID, status, code or resolvable patient. Observations about non-patient subjects are out of scope. A subject-filtered search leaves observations without a subject outside its coverage. Keep source units. Omit address, contacts, notes and reference ranges with clinical approval.

## 3. Validation

Cutover requires all four:

1. **Reconciliation.** At the final source freeze, independently list in-scope `Patient` and `Observation` IDs, versions where available, and patient associations. Compare them with the raw extract and destination. Account for quarantine and verify applied deletions separately. Cross-check with `_summary=count` and block cutover on unexplained differences.
2. **Content:** a script that does not share the mapper compares 500 random records and known edge cases with the raw JSON. Zero errors in 500 means an error rate below about 0.6% (95% confidence).
3. **Patterns:** null rates, units and value ranges match the source. Repeating a load with identical source and mapper versions leaves the clinical rows unchanged.
4. **People:** clinicians compare sample charts and review every quarantine reason.

**Cutover.** Freeze legacy writes, apply the final delta or fallback extract, and repeat the four checks. Route reads to the destination with writes disabled. Compare sample reads, then enable destination writes after clinical and engineering approval.

## 4. Safety: with real PHI, under HIPAA

- **Collect less:** migrate only fields with a known use. The raw bucket is a full clinical copy: our own encryption key (CMEK), restricted access, and a lifecycle rule deleting it on a date set before cutover.
- **Limit access:** TLS, read-only source credentials, Secret Manager, private IPs, least-privilege service accounts, and Cloud Audit Logs.
- **Prevent leaks:** no names, values or search URLs (they contain patient IDs) in logs, metrics, Temporal history or error trackers.
- **Control third parties:** only services covered by a signed BAA, such as Google Cloud's, see PHI; no AI tool does. Development and tests use synthetic data.

## 5. Rollback

Use isolated destination tables. Legacy remains authoritative until destination writes are enabled. A stopped migration resumes from `migration_patient`.

| Problem | Response |
|---|---|
| Mapping bug | Fix it and re-map the affected rows from raw storage |
| Bad data before enabling destination writes | Return traffic to legacy, restore legacy writes and rebuild the isolated tables |
| Problem after enabling destination writes | Freeze destination writes, replay captured changes into legacy, reconcile, then switch traffic back |

Before enabling destination writes, take a Cloud SQL backup, set up a durable change log written in the same transaction as each clinical write, and rehearse ordered, idempotent replay into legacy. Agree on the rollback window and who authorizes it.
