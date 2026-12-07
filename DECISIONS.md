# Migration decisions

[Plan.md](Plan.md) describes the production migration. [README.md](README.md) covers the runnable import, its tests, and how AI was used.

## Extraction and resumption

- **Production.** Use Bulk Data `$export` if the legacy server supports the required scope and the source owner approves. Otherwise, record patient IDs in Postgres and fetch observations in batches. The HAPI sandbox can omit totals and expire its next-page links. Treat those links as temporary and validate the legacy server's behavior in a pilot.
- **Local import.** Full mode builds a SQLite inventory of mapped patients before fetching observations in batches of 20. The patient and observation upserts share a transaction with the checkpoint update. Rerunning the same command after a batch failure reuses the pending inventory. An interruption during discovery restarts discovery.
- **Rate and orchestration.** The local full import uses one worker and paces requests to five per second. The production plan uses Temporal for durable retries and orchestration, Postgres for progress, and proposes a shared Redis rate limiter for parallel workers.

## Mapping and data handling

- **Identity and revision order.** Local upserts use unique FHIR IDs for the single sandbox source. In production, key records by source system and ID. Treat `meta.versionId` as an opaque revision identifier and use a source-guaranteed sequence to order revisions and deletions. A newer mapper may reprocess the current revision. If the source cannot provide reliable ordering or deletions, rebuild the staged dataset during a write freeze.
- **Clinical meaning.** Preserve partial birth dates, quantity comparators, absence reasons, and components without converting units. The local reader marks `entered-in-error` observations as retracted. It stores the common result types as display text.
- **Rejected records and replay.** The local importer reports counts of malformed or mismatched records. The production plan calls for quarantine reason codes and a restricted, encrypted copy of raw resources with a defined retention period. The raw copy lets teams fix mapping rules and reprocess the data without querying the source again.

## Validation and cutover

- **Local verification.** Tests cover resumption after upstream failure, transaction rollback, and idempotent writes. The optional scale test uses generated data to verify loading 50,000 patients and 500,000 observations. Small runs against the HAPI sandbox exercised the public API separately.
- **Production reconciliation.** At the source freeze, compare an independent inventory of IDs, available versions, and patient associations with the extract and destination. Review quarantine and deletions and block cutover on unexplained gaps.
- **Rollback.** Keep legacy authoritative while reads move to the read-only destination. Once destination writes are enabled, returning to legacy requires a durable change log and rehearsed replay before redirecting traffic.
