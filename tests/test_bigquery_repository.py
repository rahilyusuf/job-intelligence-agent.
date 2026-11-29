import json
import logging
from io import StringIO
from unittest.mock import Mock

import pytest
from google.api_core import exceptions as api_errors
from google.auth.exceptions import DefaultCredentialsError, RefreshError, TransportError
from google.cloud import bigquery
from job_intelligence.bigquery_repository import BigQueryJobRepository
from job_intelligence.fixture_repository import FixtureJobRepository
from job_intelligence.jobs import (
    InvalidSearchLimit,
    Job,
    RepositoryQueryError,
    lookup_job,
    search_jobs,
)
from job_intelligence.logging_config import configure_logging, logger
from job_intelligence.repository import create_job_repository
from job_intelligence.tools import build_get_job_tool, build_search_jobs_tool
from requests.exceptions import Timeout as RequestTimeout

from job_intelligence import bigquery_repository as adapter

_SETTINGS = {
    "project": "test-project",
    "dataset": "job_intelligence",
    "table": "raw_job_postings",
    "location": "US",
    "maximum_bytes_billed": 20 * 1024 * 1024,
    "timeout_seconds": 10,
}
_POSTING = {
    "job_id": "JOB-001",
    "title": "Software Engineer",
    "company": "Example Software",
    "location": None,
    "job_url": None,
    "description": None,
}


@pytest.fixture
def client():
    client = Mock(spec=bigquery.Client)
    client.query.return_value.result.return_value = []
    return client


@pytest.fixture
def repository(client):
    return BigQueryJobRepository(**_SETTINGS, client=client)


def test_lookup_binds_exact_id_and_maps_nullable_fields(repository, client):
    job_id = "job-'001"
    client.query.return_value.result.return_value = [{**_POSTING, "job_id": job_id}]

    assert lookup_job(repository, f" {job_id} ") == Job(
        job_id=job_id,
        title="Software Engineer",
        company="Example Software",
        location="",
        job_url="",
        description=None,
    )
    sql = client.query.call_args.args[0]
    assert "job_id = @job_id" in sql
    assert job_id not in sql
    assert "ORDER BY scraped_at DESC" in sql and "LIMIT 1" in sql
    assert _parameters(client)["job_id"].value == job_id


def test_unknown_and_blank_id_keep_lookup_response(repository, client):
    get_job = build_get_job_tool(repository)
    assert get_job(" \t") == {"job": None}
    client.query.assert_not_called()
    assert get_job("unknown") == {"job": None}
    client.query.assert_called_once()


@pytest.mark.parametrize(
    ("keywords", "location", "limit", "expected_ids"),
    [
        ("PYTHON", "", 10, ["JOB-001"]),
        ("", "  remoTe ", 10, ["JOB-002"]),
        ("DATA Analyst", "REMOTE", 10, ["JOB-002"]),
        ("", "", 20, ["JOB-001", "JOB-002"]),
        ("", "", 1, ["JOB-001"]),
        ("python", "REMOTE", 10, []),
    ],
)
def test_mocked_search_preserves_response_contract_and_binds_parameters(
    repository, client, fixture_repository, keywords, location, limit, expected_ids
):
    client.query.return_value.result.return_value = [
        build_get_job_tool(fixture_repository)(job_id)["job"] for job_id in expected_ids
    ]
    args = (keywords, location, limit)
    assert build_search_jobs_tool(repository)(*args) == build_search_jobs_tool(
        fixture_repository
    )(*args)

    sql = client.query.call_args.args[0]
    params = _parameters(client)
    assert "SELECT *" not in sql
    assert "ORDER BY job_id" in sql and "LIMIT @limit" in sql
    assert "PARTITION BY job_id ORDER BY scraped_at DESC" in sql
    assert sql.index("FROM latest") < sql.index("WHERE status IN UNNEST(@statuses)")
    assert set(params["statuses"].values) == {
        "NEW_RAW",
        "EMBEDDING_QUEUED",
        "EMBEDDING_DONE",
        "SCORED",
        "TIER2_PENDING",
        "COMPLETE",
        "SKIPPED",
    }
    assert params["location"].value == location.strip().casefold()
    assert params["limit"].value == limit
    if keywords:
        assert tuple(params["terms"].values) == tuple(keywords.casefold().split())
        assert "AND NOT EXISTS" in sql and "UNNEST(@terms)" in sql
        assert "CASEFOLD(title, NFC)" in sql and "COALESCE(description, '')" in sql
    else:
        assert "terms" not in params and "description" not in sql


def test_search_parameters_exclude_raw_values_from_sql(repository, client):
    search_jobs(repository, "private-keyword's", "private-location's", 2)
    sql = client.query.call_args.args[0]
    assert "private-" not in sql
    assert tuple(_parameters(client)["terms"].values) == ("private-keyword's",)
    assert _parameters(client)["location"].value == "private-location's"


def test_search_applies_query_deadline_result_bound_and_cost_cap(
    repository, client, monkeypatch
):
    monkeypatch.setattr(adapter, "elapsed_ms", lambda _: 2_000)
    repository.search((), "", 3)

    submit = client.query.call_args.kwargs
    assert submit["location"] == "US" and submit["timeout"] == 10
    assert submit["retry"] is None and submit["job_retry"] is None
    assert submit["job_config"].maximum_bytes_billed == 20 * 1024 * 1024
    assert submit["job_config"].to_api_repr()["jobTimeoutMs"] == "10000"
    assert submit["job_config"].use_legacy_sql is False
    result = client.query.return_value.result.call_args.kwargs
    assert result["timeout"] == 8
    assert result["max_results"] == 3
    assert result["retry"] is None and result["job_retry"] is None


def test_invalid_limit_never_submits_query(repository, client):
    assert build_search_jobs_tool(repository)(limit=21)["error_code"] == "invalid_limit"
    with pytest.raises(InvalidSearchLimit):
        repository.search((), "", 21)
    client.query.assert_not_called()


@pytest.mark.parametrize(
    ("setting", "value", "key"),
    [
        ("project", "", "BQ_PROJECT_ID"),
        ("project", "project.with.dot", "BQ_PROJECT_ID"),
        ("dataset", "dataset`", "BQ_DATASET"),
        ("table", "raw-*", "BQ_TABLE"),
        ("location", "", "BQ_LOCATION"),
        ("timeout_seconds", 0, "BQ_QUERY_TIMEOUT_SECONDS"),
        ("maximum_bytes_billed", 0, "BQ_MAX_BYTES_BILLED"),
    ],
)
def test_invalid_configuration_is_rejected_before_constructing_client(
    monkeypatch, setting, value, key
):
    constructor = Mock()
    monkeypatch.setattr(bigquery, "Client", constructor)
    with pytest.raises(ValueError, match=key):
        BigQueryJobRepository(**{**_SETTINGS, setting: value})
    constructor.assert_not_called()


@pytest.fixture
def bigquery_environment(monkeypatch):
    monkeypatch.delenv("JOB_REPOSITORY_BACKEND", raising=False)
    for name, value in {
        "BQ_PROJECT_ID": "test-project",
        "BQ_DATASET": "job_intelligence",
        "BQ_TABLE": "raw_job_postings",
        "BQ_LOCATION": "US",
        "BQ_MAX_BYTES_BILLED": "19000000",
        "BQ_QUERY_TIMEOUT_SECONDS": "7",
    }.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def fixture_constructor(monkeypatch):
    constructor = Mock(side_effect=AssertionError("Unexpected fixture fallback"))
    monkeypatch.setattr("job_intelligence.repository.FixtureJobRepository", constructor)
    return constructor


@pytest.mark.usefixtures("bigquery_environment")
@pytest.mark.parametrize("backend", [None, "bigquery"])
def test_backend_selection_defaults_to_bigquery(
    monkeypatch, client, fixture_constructor, backend
):
    constructor = Mock(return_value=client)
    monkeypatch.setattr(bigquery, "Client", constructor)
    if backend is not None:
        monkeypatch.setenv("JOB_REPOSITORY_BACKEND", backend)

    repository = create_job_repository()
    assert isinstance(repository, BigQueryJobRepository)
    constructor.assert_called_once_with(project="test-project")
    fixture_constructor.assert_not_called()
    repository.search((), "", 1)
    assert client.query.call_args.kwargs["job_config"].maximum_bytes_billed == 19000000
    assert (
        client.query.call_args.kwargs["job_config"].to_api_repr()["jobTimeoutMs"]
        == "7000"
    )


def test_explicit_fixture_bypasses_bigquery_configuration_and_credentials(monkeypatch):
    constructor = Mock(side_effect=DefaultCredentialsError("unavailable"))
    monkeypatch.setattr(bigquery, "Client", constructor)
    monkeypatch.setenv("JOB_REPOSITORY_BACKEND", "fixture")
    monkeypatch.delenv("BQ_PROJECT_ID", raising=False)
    monkeypatch.setenv("BQ_MAX_BYTES_BILLED", "unused-invalid-budget")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "unavailable-credentials.json")

    assert isinstance(create_job_repository(), FixtureJobRepository)
    constructor.assert_not_called()


def test_unknown_backend_is_rejected(monkeypatch):
    monkeypatch.setenv("JOB_REPOSITORY_BACKEND", "unknown")
    with pytest.raises(ValueError, match="JOB_REPOSITORY_BACKEND"):
        create_job_repository()


@pytest.mark.usefixtures("bigquery_environment")
@pytest.mark.parametrize(
    "setting", ["BQ_PROJECT_ID", "BQ_DATASET", "BQ_TABLE", "BQ_LOCATION"]
)
def test_missing_bigquery_configuration_fails_before_client_creation(
    monkeypatch, fixture_constructor, setting
):
    constructor = Mock()
    monkeypatch.setattr(bigquery, "Client", constructor)
    monkeypatch.delenv(setting)

    with pytest.raises(ValueError, match=rf"{setting} is required"):
        create_job_repository()
    constructor.assert_not_called()
    fixture_constructor.assert_not_called()


@pytest.mark.usefixtures("bigquery_environment")
@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (
            DefaultCredentialsError("private-credential-path"),
            "Configure Application Default Credentials",
        ),
        (
            TransportError("private-credential-transport"),
            "BigQuery repository initialization failed",
        ),
    ],
)
def test_bigquery_startup_failure_is_clear_and_does_not_fall_back(
    monkeypatch, fixture_constructor, failure, message
):
    monkeypatch.setattr(bigquery, "Client", Mock(side_effect=failure))
    with pytest.raises(RuntimeError, match=message) as caught:
        create_job_repository()

    assert "private-" not in str(caught.value)
    assert caught.value.__suppress_context__
    fixture_constructor.assert_not_called()


@pytest.mark.usefixtures("bigquery_environment")
def test_bigquery_query_failures_keep_the_selected_backend(
    monkeypatch, client, fixture_constructor
):
    constructor = Mock(return_value=client)
    monkeypatch.setattr(bigquery, "Client", constructor)
    client.query.side_effect = api_errors.Forbidden("private-query-failure")

    repository = create_job_repository()
    assert build_get_job_tool(repository)("JOB-001") == {
        "error_code": "repository_permission_denied",
        "error": "The job catalog could not be accessed.",
    }
    assert build_search_jobs_tool(repository)() == {
        "error_code": "repository_permission_denied",
        "error": "The job catalog could not be accessed.",
    }
    assert client.query.call_count == 2
    constructor.assert_called_once()
    fixture_constructor.assert_not_called()


@pytest.fixture
def json_logs(monkeypatch):
    old_level = logger.level
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "propagate", True)
    monkeypatch.setenv("LOG_FORMAT", "json")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    configure_logging()
    output = StringIO()
    handler = logging.getHandlerByName("job-intelligence-application")
    handler.setStream(output)
    yield output
    for handler in logger.handlers[:]:
        if handler.name == "job-intelligence-application":
            logger.removeHandler(handler)
            handler.close()
    logger.setLevel(old_level)


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (
            DefaultCredentialsError("private-credential-path"),
            "repository_permission_denied",
        ),
        (RefreshError("private-refresh-token"), "repository_permission_denied"),
        (PermissionError("private-credential-path"), "repository_permission_denied"),
        (TransportError("private-credential-transport"), "repository_query_failed"),
        (RequestTimeout("private-credential-transport"), "repository_timeout"),
    ],
)
def test_client_initialization_sanitizes_expected_auth_failures(
    monkeypatch, json_logs, failure, code
):
    monkeypatch.setattr(bigquery, "Client", Mock(side_effect=failure))
    with pytest.raises(RepositoryQueryError) as caught:
        BigQueryJobRepository(**_SETTINGS)

    assert caught.value.code == code
    assert "private-" not in str(caught.value)
    assert caught.value.__suppress_context__
    assert json_logs.getvalue() == ""


class UnreadableErrorDetails(api_errors.BadRequest):
    @property
    def errors(self):
        raise RuntimeError("private-metadata")


@pytest.mark.parametrize(
    ("failure", "code", "exception_type"),
    [
        (
            api_errors.Forbidden("private-details"),
            "repository_permission_denied",
            "Forbidden",
        ),
        (TimeoutError("private-details"), "repository_timeout", "TimeoutError"),
        (
            api_errors.DeadlineExceeded("private-details"),
            "repository_timeout",
            "DeadlineExceeded",
        ),
        (
            api_errors.BadRequest("private-details"),
            "repository_query_failed",
            "BadRequest",
        ),
        (
            api_errors.Forbidden("private-details", errors=None),
            "repository_permission_denied",
            "Forbidden",
        ),
        (
            api_errors.BadRequest("private-details", errors=12),
            "repository_query_failed",
            "BadRequest",
        ),
        (
            api_errors.BadRequest(
                "private-details", errors=[None, "invalid", {"reason": []}, {}]
            ),
            "repository_query_failed",
            "BadRequest",
        ),
        (
            api_errors.BadRequest(
                "private-details", errors=[None, {"reason": {}}, {"reason": "timeout"}]
            ),
            "repository_timeout",
            "BadRequest",
        ),
        (
            api_errors.BadRequest(None, errors=[{"reason": "stopped"}]),
            "repository_query_failed",
            "BadRequest",
        ),
        (
            api_errors.BadRequest(
                "Job timed out after private-details", errors=[{"reason": "stopped"}]
            ),
            "repository_timeout",
            "BadRequest",
        ),
        (
            UnreadableErrorDetails("private-details"),
            "repository_query_failed",
            "Exception",
        ),
        (
            RefreshError("private-refresh-token"),
            "repository_permission_denied",
            "RefreshError",
        ),
        (
            api_errors.Forbidden(
                "private-details", errors=[{"reason": "rateLimitExceeded"}]
            ),
            "repository_query_failed",
            "Forbidden",
        ),
    ],
)
def test_query_failure_becomes_safe_tool_error_and_is_logged_once(
    repository, client, json_logs, failure, code, exception_type
):
    client.query.return_value.result.side_effect = failure
    response = build_search_jobs_tool(repository)("private-keyword", "private-location")
    assert response["error_code"] == code
    assert "private-" not in response["error"]
    output = json_logs.getvalue()
    assert "private-" not in output
    records = [json.loads(line) for line in output.splitlines()]
    assert [record["event"] for record in records] == [
        "tool.started",
        "repository.query.started",
        "repository.query.failed",
    ]
    failed = records[-1]
    assert failed["error_code"] == code and failed["exception_type"] == exception_type
    assert failed["status"] == "failed" and failed["duration_ms"] >= 0


@pytest.mark.parametrize("phase", ["submission", "result", "budget_exhausted"])
def test_client_timeout_does_not_retry_or_cancel(
    repository, client, monkeypatch, json_logs, phase
):
    job = client.query.return_value
    if phase == "submission":
        client.query.side_effect = RequestTimeout("private-transport-message")
    elif phase == "result":
        job.result.side_effect = TimeoutError("private-result-message")
    else:
        monkeypatch.setattr(adapter, "elapsed_ms", lambda _: 10_000)

    assert build_get_job_tool(repository)("private-job-id") == {
        "error_code": "repository_timeout",
        "error": "The job catalog query timed out. Please try again.",
    }
    client.query.assert_called_once()
    if phase == "result":
        job.result.assert_called_once()
    else:
        job.result.assert_not_called()
    job.cancel.assert_not_called()
    output = json_logs.getvalue()
    assert "private-" not in output
    records = [json.loads(line) for line in output.splitlines()]
    (failed,) = [
        record for record in records if record["event"] == "repository.query.failed"
    ]
    assert failed["error_code"] == "repository_timeout"
    assert all(record["event"] != "tool.failed" for record in records)


def test_lookup_permission_error_returns_a_safe_response(repository, client):
    client.query.side_effect = api_errors.Forbidden("private-details")
    assert build_get_job_tool(repository)("private-job-id") == {
        "error_code": "repository_permission_denied",
        "error": "The job catalog could not be accessed.",
    }


def test_completed_query_logs_row_count_without_payload(repository, client, json_logs):
    client.query.return_value.result.return_value = [
        {**_POSTING, "description": "private-description"}
    ]
    build_get_job_tool(repository)("private-id")
    output = json_logs.getvalue()
    assert "private-" not in output
    records = [json.loads(line) for line in output.splitlines()]
    (completion,) = [
        record for record in records if record["event"] == "repository.query.completed"
    ]
    assert completion["operation"] == "lookup" and completion["row_count"] == 1
    assert completion["status"] == "success" and completion["outcome"] == "found"
    assert completion["duration_ms"] >= 0


def _parameters(client):
    return {
        param.name: param
        for param in client.query.call_args.kwargs["job_config"].query_parameters
    }
