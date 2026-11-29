# Job Intelligence Agent

A Google ADK agent for conversational job intelligence. It searches a job catalog
by keyword and location and looks up records by their exact job IDs. The default
catalog is read-only BigQuery. The local fixture is for offline development and tests.

## Set up on Windows

Install uv with WinGet, then open a new PowerShell window if `uv` is missing from
the current `PATH`.

```powershell
winget install --id=astral-sh.uv -e
```

From the repository root, install Python 3.13 and sync the locked dependencies.

```powershell
uv python install 3.13
uv sync --locked
```

If Windows Application Control blocks a module in uv-managed Python, install the
Python.org distribution and open a new PowerShell window. Then sync the project
with the system interpreter.

```powershell
winget install --id=Python.Python.3.13 -e --source winget
uv sync --locked --no-managed-python
```

## Configure the Gemini Developer API

For first-time setup, copy the template to the agent directory so ADK can load it.

```powershell
Copy-Item .env.example agents/job_intelligence/.env
```

Set `GOOGLE_API_KEY` in that local file using a key from [Google AI Studio](https://aistudio.google.com/app/apikey).
Leave `GOOGLE_GENAI_USE_ENTERPRISE=FALSE` for the Developer API. Set
`JOB_INTELLIGENCE_MODEL` to override the default `gemini-3.5-flash-lite` model.
Keep the local `.env` out of version control.

## Configure Vertex AI with Google Cloud credentials

For Vertex AI, keep the settings together in the repository-root `.env`.
ADK loads the nearest `.env` it finds, so an `agents/job_intelligence/.env`
copied from the Developer API template takes precedence over the root file.

```dotenv
GOOGLE_GENAI_USE_ENTERPRISE=TRUE
GOOGLE_CLOUD_PROJECT=your-project-id
GOOGLE_CLOUD_LOCATION=global
```

Set up Application Default Credentials with `gcloud auth application-default login`
and restart ADK after editing `.env`. [ADK Google Cloud setup](https://adk.dev/get-started/google-cloud/)

## Use the read-only BigQuery catalog

Add these settings to the `.env` that ADK loads for this agent, then restart it.
Omitting `JOB_REPOSITORY_BACKEND` selects BigQuery. BigQuery mode requires
`BQ_PROJECT_ID`, `BQ_DATASET`, `BQ_TABLE`, and `BQ_LOCATION`.

```dotenv
JOB_REPOSITORY_BACKEND=bigquery
BQ_PROJECT_ID=agentic-job-harvester-v2
BQ_DATASET=job_intelligence
BQ_TABLE=raw_job_postings
BQ_LOCATION=US
BQ_MAX_BYTES_BILLED=20971520
BQ_QUERY_TIMEOUT_SECONDS=10
```

BigQuery uses Application Default Credentials independently of the model's
authentication settings. For local development, use `gcloud auth application-default
login`. For a hosted runtime, attach a dedicated service account with BigQuery
Job User on the query project and BigQuery Data Viewer on the approved table.
The configured project is both the table project and the query project.
[Application Default Credentials](https://docs.cloud.google.com/docs/authentication/application-default-credentials)
· [BigQuery IAM roles](https://docs.cloud.google.com/bigquery/docs/access-control)

The default query budget is 20 MiB in bytes billed and the default timeout is
10 seconds. Broad text searches can scan retained partitions even when few
results are returned. A query over budget returns a safe catalog error. Stored
postings may no longer be open.

Missing configuration or unavailable Application Default Credentials fail startup.
Token refresh and table permissions are checked when a query runs. A failed query
returns a safe catalog error and keeps the BigQuery backend selected.

For offline repository development and testing, explicitly set
`JOB_REPOSITORY_BACKEND=fixture` in the launch environment ADK uses, then restart
the agent. Fixture mode needs no BigQuery configuration or credentials. Model
credentials are separate if you use the ADK chat interface.

## Run locally

Launch the ADK development web UI from the repository root.

```powershell
uv run --locked adk web agents
```

Open [the local ADK UI](http://localhost:8000), select `job_intelligence`, and ask
“Find architect jobs in London and show their job IDs.” Then ask for a specific
job using one of the returned IDs.

For the terminal interface, run the following command and enter `exit` when done.

```powershell
uv run --locked adk run agents/job_intelligence
```

If Windows Application Control blocks the generated `adk.exe` launcher, run the
installed CLI entry point through Python. Choose either the web or terminal command.

```powershell
uv run --locked python -c 'from google.adk.cli import main; main()' web agents
uv run --locked python -c 'from google.adk.cli import main; main()' run agents/job_intelligence
```

## Application logging

Set these values in the agent's `.env` or in the launch environment. ADK can
override shell values with those in the agent's `.env`. Restart the process
after changing settings.

| Setting | Development | Production |
| --- | --- | --- |
| `APP_ENV` | `development` | `production` |
| `LOG_LEVEL` | `DEBUG` | `INFO` |
| `LOG_FORMAT` | `console` | `json` |

`LOG_LEVEL` accepts `DEBUG`, `INFO`, `WARNING`, `ERROR`, and `CRITICAL` and defaults
to `INFO`. If `LOG_FORMAT` is unset or invalid, `APP_ENV=production` selects JSON
and other environments use console output. Both formats write application events
to stderr in ADK Web and CLI. JSON emits one record per line with `timestamp`
and `severity` fields for Cloud Logging. Repository timing is visible at `DEBUG`.
Missing jobs are normal `INFO` outcomes.

Application records contain operation metadata and sanitized failure codes and
types. ADK and Uvicorn control their own diagnostic output separately.

## Run checks

The test suite uses local fixture data. After dependency setup, it runs offline
without any API keys.

```powershell
uv run --locked python -m pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
```

See [the architecture notes](docs/architecture.md) for the repository boundary and
future Google Cloud Agent Platform authentication.
