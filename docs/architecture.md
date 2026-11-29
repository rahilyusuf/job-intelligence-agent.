# Architecture

## Repository responsibility

`job-intelligence-agent` answers conversational questions about job records.
`agentic-job-harvester` owns ingestion, normalization, BigQuery persistence, and
embeddings. Lookup and search default to a read-only BigQuery connection to the
Harvester catalog. Developers and tests select the local fixture explicitly for
offline use.

## Lookup flow

1. ADK discovers `root_agent` in `agents/job_intelligence/agent.py`. That module
   selects the repository at startup and shares it across both tools.
2. The tool delegates to the application lookup in `jobs.py` and returns an object
   with a `job` key. Its value is a job record or `null` for a blank or unknown ID.
3. The application trims surrounding whitespace and uses the read-only
   `JobRepository.get_by_id` protocol. IDs are case-sensitive. The fixture adapter
   loads bundled JSON once per repository instance, indexes it by ID, and returns
   job records that include `job_url`. It accepts the original fixture fields and
   maps exported fields such as `jobId`, `companyName`, `jobUrl`, and
   `descriptionText` to the domain model.

The application and fixture adapter can be imported and exercised without ADK.

`JOB_REPOSITORY_BACKEND=fixture` bypasses BigQuery configuration and credentials.
In BigQuery mode, missing configuration or unavailable Application Default
Credentials fail startup. Token refresh and table permissions are checked at
query time. Query failures return safe errors through the tools and keep the
selected backend.

## Search flow

The agent calls `search_jobs(keywords="", location="", limit=10)` for job discovery.
The domain validates input and delegates to the repository's bounded `search`
method. Keywords split on whitespace. Every term must match a substring of the
title or optional description, in any order. Location matches a trimmed
substring of the location field. Both filters are case-insensitive and both
must pass when supplied. Blank filters impose no restriction.

Matches are sorted by ascending `job_id`, then limited. The limit must be an
integer from 1 to 20. The tool returns `count` for the number of returned jobs
and a `jobs` array with each job's `job_id`, `title`, `company`, `location`, and
`job_url`. No matches returns `{"count": 0, "jobs": []}`. Invalid limits return
an error with `error_code` set to `invalid_limit`.

The fixture adapter searches its in-memory catalog. BigQuery applies filters,
ordering, and the result limit in SQL. Fixture matching uses Python `casefold()`.
BigQuery also applies NFC normalization, so canonically equivalent spellings can
match there even when they differ in fixture mode.

## Read-only BigQuery adapter

Stage A verified `agentic-job-harvester-v2.job_intelligence.raw_job_postings` in
`US`. It has daily `scraped_at` partitions with 365-day retention and clusters on
`status` and `company`. The domain maps `job_id`, `title`, `company`, `location`,
`job_url`, and `description`. There is no separate application URL. A missing
location or URL maps to an empty string. Descriptions are omitted from tool results.

Each query uses explicit projections and bound parameters. For duplicate IDs,
the most recent scrape wins, with field-based tie-breakers, before filtering.
Search accepts the seven Harvester processing states (`NEW_RAW`,
`EMBEDDING_QUEUED`, `EMBEDDING_DONE`, `SCORED`, `TIER2_PENDING`, `COMPLETE`,
`SKIPPED`). Unknown states are excluded. `NEW_RAW` means the posting was newly
ingested. `SKIPPED` can reflect a scoring veto. Both remain searchable as stored
postings. Neither status confirms that the posting is open.

Search without keywords avoids scanning descriptions. Queries use no implicit
date cutoff, which preserves lookup and search across the retained catalog.
The adapter caps bytes billed and passes the configured timeout to query
submission. Result polling gets the remaining budget and is skipped if that
budget is exhausted. BigQuery also receives a server-side job timeout. Its stop
is best effort, so a submitted job can remain running after the client times
out. The adapter issues neither a retry nor a separate cancellation request.
[BigQuery job timeout](https://docs.cloud.google.com/bigquery/docs/reference/rest/v2/Job)

BigQuery permission, timeout, and execution failures return distinct safe tool
error codes. Query diagnostics contain operation, status, duration, and result
count or a sanitized failure type and code.
[BigQuery parameterized queries](https://docs.cloud.google.com/bigquery/docs/parameterized-queries)

Offline tests verify parameter binding and response compatibility using mocked
rows. An optional live SQL check can use one capped, read-only query against a
pre-existing test table with known results. Keep it opt-in and outside the
default test run.

## Future Google Cloud Agent Platform authentication

The [local Gemini Developer API setup](../README.md#configure-the-gemini-developer-api)
uses an AI Studio key. A future Agent Platform setup would use Application Default
Credentials. For local development, run `gcloud auth application-default login`.
Set `GOOGLE_GENAI_USE_ENTERPRISE=TRUE`, `GOOGLE_CLOUD_PROJECT`, and
`GOOGLE_CLOUD_LOCATION` for the approved project and location. For a hosted
workload, use a workload identity with the required IAM permissions. [Agent Platform authentication guide](https://adk.dev/get-started/google-cloud/)

A2A, A2UI, Gemini Enterprise deployment, and additional agents are deferred to
later milestones.
