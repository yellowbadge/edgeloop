# Data Rights Policy

Deny by default. Unknown provider, purpose or policy → blocked. Not legal advice.

## Purposes
`ingest, persist, research, train, simulate, validate, export_local, publish, third_party_process`. Each policy lists allowed purposes; absence means denied.

| Purpose | synthetic-v1 | user-import (default) | upstox-private-v1 |
|---|---|---|---|
| ingest | yes | with manifest | yes |
| persist | yes | declared | private |
| research | yes | declared | private |
| train / validate / simulate | yes | declared | private |
| export_local | yes | declared | private |
| publish | yes | declared | **no** |
| third_party_process | yes | declared | **no** |

## Rules
1. Every dataset and derivative carries lineage; its rights are the **intersection** of all sources. Aggregating, transforming or training does not widen them.
2. Checked at ingest, persist, feature build, training, simulation, validation, export, outbound call and publication, by one `rights.require(purpose, artifact)` function.
3. A policy older than 90 days or `unreviewed` blocks new ingestion.
4. A blocked action records audit metadata only, never the data.
5. Import manifest (required): source, licence reference, rights holder, permitted purposes, acquisition date, coverage, expiry, and the user's attestation. An attestation is recorded, not verified.
6. Outbound Claude requests pass an allow-list schema **and** the rights check; redaction alone is not permission.
7. Restricted data never enters the repository, logs, test fixtures, screenshots, bug reports or a development AI session.
8. The open-source licence covers code only.

## Storage location
Data lives in `~/Library/Application Support/EdgeLoop`. Folders synced to iCloud or similar are refused for provider data, because syncing copies it to a third party and may evict files.

**M1:** `synthetic-v1` and `user-import` are implemented. The Upstox policy stays on paper until that provider is authorised.
